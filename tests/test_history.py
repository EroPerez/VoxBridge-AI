import contextlib
import io
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from voxbridge.history import HistoryStore, main, seal, unseal, unlock_passphrase, SERVICE
from voxbridge.mcp import TOOLS, handle
from voxbridge.studio import Server, Session

try:
    import cryptography
except ImportError:
    cryptography = None

PASSPHRASE = "a-long-random-test-passphrase"


class FakeRing:
    def __init__(self):
        self.store = {}

    def get_password(self, service, profile):
        return self.store.get((service, profile))

    def set_password(self, service, profile, secret):
        self.store[(service, profile)] = secret

    def delete_password(self, service, profile):
        self.store.pop((service, profile), None)


@unittest.skipUnless(cryptography, "cryptography optional dependency unavailable")
class HistoryCryptoTest(unittest.TestCase):
    def test_roundtrip_tamper_and_wrong_key(self):
        payload = b"meeting transcript"
        sealed = seal(payload, PASSPHRASE)
        self.assertNotIn(payload, sealed)
        self.assertEqual(unseal(sealed, PASSPHRASE), payload)
        with self.assertRaises(ValueError):
            unseal(sealed, "incorrect-test-passphrase")
        damaged = sealed[:-1] + bytes([sealed[-1] ^ 1])
        with self.assertRaises(ValueError):
            unseal(damaged, PASSPHRASE)
        with self.assertRaises(ValueError):
            unseal(b"short", PASSPHRASE)

    def test_unlock_sources(self):
        with self.assertRaises(ValueError):
            unlock_passphrase()
        with self.assertRaises(ValueError):
            unlock_passphrase(profile="x", file="y")
        ring = FakeRing()
        ring.set_password(SERVICE, "profile", PASSPHRASE)
        with patch("voxbridge.voice_vault.trusted_keyring", return_value=ring):
            self.assertEqual(unlock_passphrase(profile="profile"), PASSPHRASE)
        with patch("voxbridge.voice_vault.trusted_keyring", return_value=FakeRing()):
            with self.assertRaises(ValueError):
                unlock_passphrase(profile="missing")
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "key.txt"
            path.write_text(PASSPHRASE + "\n")
            self.assertEqual(unlock_passphrase(file=str(path)), PASSPHRASE)
            path.write_text("short")
            with self.assertRaises(ValueError):
                unlock_passphrase(file=str(path))


@unittest.skipUnless(cryptography, "cryptography optional dependency unavailable")
class HistoryStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "meetings.sqlite"

    def tearDown(self):
        self.tmp.cleanup()

    def test_lifecycle_and_plaintext_absence(self):
        store = HistoryStore(self.db, PASSPHRASE)
        try:
            secret = "unique-secret-transcript-token"
            session_id = store.add_session("es", "en",
                                           [{"channel": 0, "original": secret, "translated": "hidden"}])
            listing = store.list_sessions()
            self.assertEqual(len(listing), 1)
            self.assertEqual((listing[0]["id"], listing[0]["source"], listing[0]["target"],
                              listing[0]["segments"]), (session_id, "es", "en", 1))
            self.assertNotIn(secret.encode(), self.db.read_bytes())
            fetched = store.get_session(session_id)
            self.assertEqual(fetched["segments"][0]["original"], secret)
            self.assertEqual(fetched["segments"][0]["translated"], "hidden")
            store.delete_session(session_id)
            self.assertEqual(store.list_sessions(), [])
            with self.assertRaises(ValueError):
                store.get_session(session_id)
        finally:
            store.close()

    def test_retention_prune_and_validation(self):
        now = datetime(2026, 12, 19, tzinfo=timezone.utc)
        store = HistoryStore(self.db, PASSPHRASE, now=lambda: now)
        try:
            store.add_session("en", "es", [{"channel": 1, "original": "hello", "translated": "hola"}],
                              retention_days=1, started=now)
            self.assertEqual(len(store.list_sessions()), 1)
            self.assertEqual(store.prune(now=datetime(2027, 1, 1, tzinfo=timezone.utc)), 1)
            self.assertEqual(store.list_sessions(), [])
            with self.assertRaises(ValueError):
                store.add_session("fr", "es", [])
            with self.assertRaises(ValueError):
                store.add_session("en", "es", [], retention_days=0)
            with self.assertRaises(ValueError):
                store.add_session("en", "es", [{"channel": 5, "original": "x"}])
            with self.assertRaises(ValueError):
                store.add_session("en", "es", [{"channel": 0, "original": 42}])
        finally:
            store.close()

    def test_locked_store_refuses_transcript_access(self):
        store = HistoryStore(self.db, PASSPHRASE)
        session_id = store.add_session("en", "es", [{"channel": 0, "original": "hi", "translated": "hola"}])
        store.close()
        locked = HistoryStore(self.db)
        try:
            self.assertEqual(len(locked.list_sessions()), 1)
            with self.assertRaises(ValueError):
                locked.get_session(session_id)
            with self.assertRaises(ValueError):
                locked.add_session("en", "es", [])
        finally:
            locked.close()

    def test_cli_enroll_list_show_delete_and_prune(self):
        ring = FakeRing()
        out = io.StringIO()
        with patch("voxbridge.voice_vault.trusted_keyring", return_value=ring), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["enroll", "--db", str(self.db), "--keyring-profile", "test-profile"]), 0)
            self.assertEqual(main(["enroll", "--db", str(self.db), "--keyring-profile", "test-profile"]), 1)
        self.assertTrue(self.db.is_file())
        key_file = Path(self.tmp.name) / "key.txt"
        key_file.write_text(ring.store[(SERVICE, "test-profile")])
        store = HistoryStore(self.db, ring.store[(SERVICE, "test-profile")])
        store.add_session("es", "en", [{"channel": 0, "original": "hola", "translated": "hello"}])
        store.close()
        base = ["--db", str(self.db)]
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["list", *base]), 0)
            self.assertEqual(json.loads(out.getvalue().strip())[0]["source"], "es")
            out.seek(0); out.truncate()
            self.assertEqual(main(["show", *base, "--passphrase-file", str(key_file), "--session", "1"]), 0)
            self.assertIn("hola", out.getvalue())
            out.seek(0); out.truncate()
            self.assertEqual(main(["delete", *base, "--session", "1"]), 1)
            self.assertEqual(main(["delete", *base, "--session", "1", "--confirm-delete"]), 0)
            self.assertEqual(main(["prune", *base]), 0)
            self.assertIn("Pruned 0", out.getvalue())
        with patch("voxbridge.history.data_root", return_value=Path(self.tmp.name) / "empty"), \
             contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["list"]), 1)


@unittest.skipUnless(cryptography, "cryptography optional dependency unavailable")
class McpServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "meetings.sqlite"
        self.store = HistoryStore(self.db, PASSPHRASE)
        self.store.add_session("es", "en", [{"channel": 0, "original": "hola", "translated": "hello"}])

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_initialize_tools_and_calls(self):
        response = handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                           "params": {"protocolVersion": "2025-03-26"}}, self.store)
        self.assertEqual(response["result"]["protocolVersion"], "2025-03-26")
        self.assertIn("tools", response["result"]["capabilities"])
        listed = handle({"id": 2, "method": "tools/list"}, self.store)["result"]["tools"]
        self.assertEqual([tool["name"] for tool in listed], [tool["name"] for tool in TOOLS])
        listing = handle({"id": 3, "method": "tools/call",
                          "params": {"name": "meetings_list", "arguments": {}}}, self.store)
        self.assertEqual(json.loads(listing["result"]["content"][0]["text"])["meetings"][0]["source"], "es")
        fetched = handle({"id": 4, "method": "tools/call",
                          "params": {"name": "meeting_get", "arguments": {"id": 1}}}, self.store)
        self.assertEqual(json.loads(fetched["result"]["content"][0]["text"])["segments"][0]["original"], "hola")

    def test_errors_and_notifications(self):
        missing = handle({"id": 5, "method": "tools/call",
                          "params": {"name": "meeting_get", "arguments": {"id": 99}}}, self.store)
        self.assertTrue(missing["result"]["isError"])
        bad_id = handle({"id": 6, "method": "tools/call",
                         "params": {"name": "meeting_get", "arguments": {"id": "1"}}}, self.store)
        self.assertTrue(bad_id["result"]["isError"])
        unknown = handle({"id": 7, "method": "tools/call", "params": {"name": "delete_everything"}}, self.store)
        self.assertTrue(unknown["result"]["isError"])
        self.assertEqual(handle({"id": 8, "method": "nope"}, self.store)["error"]["code"], -32601)
        self.assertEqual(handle({"jsonrpc": "2.0", "id": 9}, self.store)["error"]["code"], -32600)
        self.assertIsNone(handle({"method": "notifications/initialized"}, self.store))
        self.assertEqual(handle("not-a-dict", self.store)["error"]["code"], -32600)

    def test_stdio_end_to_end(self):
        key_file = Path(self.tmp.name) / "key.txt"
        key_file.write_text(PASSPHRASE)
        request = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2024-11-05"}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                        "params": {"name": "meeting_get", "arguments": {"id": 1}}}),
        ]) + "\nnot json\n"
        result = subprocess.run([sys.executable, "-m", "voxbridge.mcp", "--db", str(self.db),
                                 "--passphrase-file", str(key_file)],
                                input=request, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
        self.assertEqual([line.get("id") for line in lines], [1, 2, 3, None])
        self.assertEqual(lines[-1]["error"]["code"], -32700)
        self.assertIn("hola", lines[2]["result"]["content"][0]["text"])


@unittest.skipUnless(cryptography, "cryptography optional dependency unavailable")
class StudioRecordingTest(unittest.TestCase):
    class FakeStore:
        def __init__(self):
            self.saved = None
            self.closed = False

        def add_session(self, source, target, segments, retention_days=None, started=None, ended=None):
            self.saved = (source, target, list(segments), retention_days)
            return 7

        def close(self):
            self.closed = True

    def run_session(self, store, captions):
        session = Session()
        session.recorder = store
        session.record_meta = ("es", "en", 30)
        session.record_started = datetime.now(timezone.utc)
        session.record_segments = []
        session.status = "starting"
        lines = ["ACTIVE — phrase interpretation"] + [
            "VB_EVENT " + json.dumps(caption) for caption in captions]
        class Child:
            stdout = io.StringIO("\n".join(lines))
            def wait(self):
                return 0
        session.read(Child())
        return session

    def test_captions_are_recorded_and_finalized(self):
        store = self.FakeStore()
        session = self.run_session(store, [
            {"type": "caption", "channel": 0, "original": "Hola", "translated": "Hello"},
            {"type": "caption", "channel": 1, "original": "Hello", "translated": "Hola"}])
        self.assertTrue(store.closed)
        self.assertIsNone(session.recorder)
        source, target, segments, retention = store.saved
        self.assertEqual((source, target, retention), ("es", "en", 30))
        self.assertEqual([entry["original"] for entry in segments], ["Hola", "Hello"])
        self.assertTrue(all("time" in entry for entry in segments))
        self.assertTrue(any(e["kind"] == "log" and "Meeting #7" in e["text"] for e in session.events))
        self.assertFalse(session.snapshot()["recording"])

    def test_api_requires_explicit_recording_consent(self):
        server = Server()
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            base = dict(config="installed.example", mine="es", theirs="en", consent=True,
                        mic="mic", headphones="out", outMode="translate", inMode="translate")
            cases = [({**base, "record": True}, "consent"),
                     ({**base, "record": True, "record_consent": True}, "subtitles"),
                     ({**base, "record": True, "record_consent": True, "captions": True}, "keyring profile"),
                     ({**base, "record": True, "record_consent": True, "captions": True,
                       "historyProfile": "ok profile!"}, "keyring profile"),
                     ({**base, "record": True, "record_consent": True, "captions": True,
                       "historyProfile": "profile", "recordRetention": 0}, "retention")]
            with patch("voxbridge.studio.LIVE_SUPPORTED", True), patch("voxbridge.studio.sys.platform", "linux"):
                for payload, expected in cases:
                    request = Request(server.origin + "/api/start",
                                      headers={"X-VoxBridge-Token": server.token,
                                               "Content-Type": "application/json",
                                               "Origin": server.origin},
                                      data=json.dumps(payload).encode())
                    with self.assertRaises(HTTPError) as context:
                        urlopen(request, timeout=4)
                    self.assertEqual(context.exception.code, 400)
                    self.assertIn(expected, json.loads(context.exception.read())["error"])
            self.assertFalse(server.session.snapshot()["recording"])
        finally:
            server.shutdown()
            server.server_close()
            worker.join()


if __name__ == "__main__":
    unittest.main()