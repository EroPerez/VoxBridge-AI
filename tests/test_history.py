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
from voxbridge.history_export import format_session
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
class HistoryExportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "meetings.sqlite"
        self.store = HistoryStore(self.db, PASSPHRASE)
        self.session_id = self.store.add_session(
            "es", "en",
            [{"channel": 0, "original": "Hola", "translated": "Hello",
              "time": "2026-12-26T10:00:00+00:00"},
             {"channel": 1, "original": "Mundo", "translated": "World",
              "time": "2026-12-26T10:00:05+00:00"},
             {"channel": 0, "original": "Adiós", "translated": "Goodbye"}],
            started=datetime(2026, 12, 26, 10, tzinfo=timezone.utc))
        self.session = self.store.get_session(self.session_id)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_text_and_markdown(self):
        txt = format_session(self.session, "txt")
        self.assertIn("VoxBridge meeting #", txt)
        self.assertIn("es -> en", txt)
        self.assertIn("[00:00:00] You\nHola\nHello", txt)
        self.assertIn("[00:00:05] Them\nMundo\nWorld", txt)
        # The segment without timestamp follows the previous cue estimate (2 s).
        self.assertIn("[00:00:07] You\nAdiós\nGoodbye", txt)
        md = format_session(self.session, "md")
        self.assertIn("# VoxBridge meeting", md)
        self.assertIn("## [00:00:00] You", md)
        self.assertIn("*Hello*", md)
        mono = format_session(self.session, "txt", mono=True)
        self.assertNotIn("Hello", mono)
        self.assertNotIn("World", mono)
        self.assertIn("Adiós", mono)

    def test_subtitles(self):
        srt = format_session(self.session, "srt")
        self.assertIn("1\n00:00:00,000 --> 00:00:05,000\nHola\nHello", srt)
        self.assertIn("00:00:05,000 --> 00:00:07,000", srt)
        self.assertIn("00:00:07,000 --> 00:00:09,000\nAdiós\nGoodbye", srt)
        vtt = format_session(self.session, "vtt")
        self.assertTrue(vtt.startswith("WEBVTT"))
        self.assertIn("00:00:00.000 --> 00:00:05.000", vtt)
        with self.assertRaises(ValueError):
            format_session(self.session, "pdf")

    def test_empty_session_exports(self):
        empty = self.store.get_session(self.store.add_session("en", "es", []))
        self.assertEqual(format_session(empty, "srt"), "")
        self.assertTrue(format_session(empty, "vtt").startswith("WEBVTT"))
        self.assertIn("Segments: 0", format_session(empty, "txt"))

    def test_cli_export_writes_and_never_overwrites(self):
        key_file = Path(self.tmp.name) / "key.txt"
        key_file.write_text(PASSPHRASE)
        out = Path(self.tmp.name) / "meeting.md"
        base = ["--db", str(self.db), "--passphrase-file", str(key_file)]
        args = ["export", *base, "--session", str(self.session_id),
                "--format", "md", "--output", str(out)]
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(main(args), 0)
            summary = json.loads(stream.getvalue().strip())
        self.assertEqual(summary["output"], str(out.resolve()))
        self.assertEqual(summary["format"], "md")
        self.assertNotIn("Hola", json.dumps(summary))
        self.assertIn("*Hello*", out.read_text(encoding="utf-8"))
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(main(args), 1)
        self.assertIn("already exists", errors.getvalue())
        # A locked store (no key source) refuses the export.
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["export", "--db", str(self.db), "--session", "1",
                                   "--format", "txt", "--output",
                                   str(Path(self.tmp.name) / "locked.txt")]), 1)
        self.assertFalse((Path(self.tmp.name) / "locked.txt").exists())


@unittest.skipUnless(cryptography, "cryptography optional dependency unavailable")
class HistorySearchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "meetings.sqlite"
        self.store = HistoryStore(self.db, PASSPHRASE)
        self.session_id = self.store.add_session("es", "en", [
            {"channel": 0, "original": "Hola mundo", "translated": "Hello world"},
            {"channel": 1, "original": "Mundo cruel", "translated": "Cruel world"},
            {"channel": 0, "original": "otro mundo", "translated": "another world"}])
        self.store.add_session("en", "es", [
            {"channel": 0, "original": "prefijo " * 60 + "AGUJA" + " sufijo " * 60,
             "translated": ""}])

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_search_finds_terms_case_insensitively(self):
        results = self.store.search("mundo")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["session"], self.session_id)
        self.assertEqual(results[0]["count"], 3)
        self.assertEqual(results[0]["matches"][0]["language"], "es")
        hello = self.store.search("HELLO")
        self.assertEqual(hello[0]["count"], 1)
        self.assertEqual(hello[0]["matches"][0]["language"], "en")
        self.assertEqual(self.store.search("zzzz-no-match"), [])

    def test_search_bounds_and_validation(self):
        bounded = self.store.search("mundo", max_matches=2)
        self.assertEqual(bounded[0]["count"], 2)
        long_hit = self.store.search("aguja")
        excerpt = long_hit[0]["matches"][0]["excerpt"]
        self.assertLessEqual(len(excerpt), 200)
        self.assertIn("AGUJA", excerpt)
        self.assertTrue(excerpt.startswith("…") and excerpt.endswith("…"))
        for bad in ("", "   ", "x" * 200, "mal\x00termino", 42):
            with self.assertRaises(ValueError):
                self.store.search(bad)
        with self.assertRaises(ValueError):
            self.store.search("mundo", max_matches=0)
        with self.assertRaises(ValueError):
            self.store.search("mundo", max_matches=51)

    def test_search_requires_unlocked_store(self):
        locked = HistoryStore(self.db)
        try:
            with self.assertRaises(ValueError):
                locked.search("hola")
        finally:
            locked.close()

    def test_cli_search(self):
        key_file = Path(self.tmp.name) / "key.txt"
        key_file.write_text(PASSPHRASE)
        base = ["--db", str(self.db), "--passphrase-file", str(key_file)]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["search", *base, "--term", "hola"]), 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["term"], "hola")
        self.assertEqual(payload["meetings"][0]["session"], self.session_id)
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(main(["search", "--db", str(self.db), "--term", "hola"]), 1)
        self.assertIn("keyring", errors.getvalue())


@unittest.skipUnless(cryptography, "cryptography optional dependency unavailable")
class HistoryImportTest(unittest.TestCase):
    class FakeASR:
        def transcribe(self, pcm, language):
            return "Hola lote"

    class FakeProviders:
        def __init__(self, asr=None):
            self.asr = asr if asr is not None else HistoryImportTest.FakeASR()
            self.translator = None
            self.tts = None
            self.s2s = None
            self.fillers = None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "meetings.sqlite"
        self.key_file = Path(self.tmp.name) / "key.txt"
        self.key_file.write_text(PASSPHRASE)
        self.audio = Path(self.tmp.name) / "meeting.wav"
        self.audio.write_bytes(b"RIFF-fake")
        self.providers = self.FakeProviders()
        self.base = ["--db", str(self.db), "--passphrase-file", str(self.key_file),
                     "--config", "unused.json", "--source", "es"]

    def tearDown(self):
        self.tmp.cleanup()

    def run_import(self, *inputs, providers=None):
        with patch("voxbridge.providers.load_providers", return_value=providers or self.providers), \
             patch("voxbridge.providers.decode_audio", return_value=b"\x00\x00"), \
             contextlib.redirect_stdout(io.StringIO()) as out, \
             contextlib.redirect_stderr(io.StringIO()):
            code = main(["import", *self.base, "--input", *inputs])
        return code, [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]

    def test_batch_creates_one_session_per_file(self):
        second = Path(self.tmp.name) / "other.wav"
        second.write_bytes(b"RIFF-fake")
        code, results = self.run_import(str(self.audio), str(second))
        self.assertEqual(code, 0)
        self.assertEqual([result["session"] for result in results], [1, 2])
        self.assertTrue(all(result["target"] == "es" for result in results))
        store = HistoryStore(self.db, PASSPHRASE)
        try:
            self.assertEqual(len(store.list_sessions()), 2)
            self.assertEqual(store.get_session(1)["segments"][0]["original"], "Hola lote")
        finally:
            store.close()

    def test_failures_are_isolated_per_file(self):
        missing = Path(self.tmp.name) / "missing.wav"
        code, results = self.run_import(str(self.audio), str(missing))
        self.assertEqual(code, 1)
        self.assertEqual(results[0]["session"], 1)
        self.assertEqual(results[1]["error"], "Invalid meeting audio file")
        store = HistoryStore(self.db, PASSPHRASE)
        try:
            self.assertEqual(len(store.list_sessions()), 1)
        finally:
            store.close()

    def test_no_speech_is_a_per_file_error(self):
        silent = type(self.providers)()
        silent.asr = type("Silent", (), {"transcribe": lambda self, pcm, language: "  "})()
        code, results = self.run_import(str(self.audio), providers=silent)
        self.assertEqual(code, 1)
        self.assertEqual(results[0]["error"], "No speech detected in the meeting file")

    def test_batch_file_bound(self):
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            code = main(["import", *self.base, "--input", *[str(self.audio)] * 51])
        self.assertEqual(code, 1)
        self.assertIn("1-50 files", errors.getvalue())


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


@unittest.skipUnless(cryptography, "cryptography optional dependency unavailable")
class StudioHistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "meetings.sqlite"
        self.ring = FakeRing()
        self.ring.set_password(SERVICE, "test-profile", PASSPHRASE)
        store = HistoryStore(self.db, PASSPHRASE)
        self.session_id = store.add_session("es", "en", [
            {"channel": 0, "original": "Hola presupuesto", "translated": "Hello budget",
             "time": "2026-12-26T10:00:00+00:00"},
            {"channel": 1, "original": "Gracias", "translated": "Thanks"}])
        store.close()
        self.server = Server()

    def tearDown(self):
        self.tmp.cleanup()
        self.server.server_close()

    def call(self, action, payload, token=None):
        request = Request(self.server.origin + "/api/" + action,
                          headers={"X-VoxBridge-Token": token or self.server.token,
                                   "Content-Type": "application/json",
                                   "Origin": self.server.origin},
                          data=json.dumps(payload).encode())
        return urlopen(request, timeout=5)

    def serve(self, body, db=None):
        worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        with patch("voxbridge.voice_vault.trusted_keyring", return_value=self.ring), \
             patch("voxbridge.history.default_db", return_value=db or self.db):
            worker.start()
            try:
                body()
            finally:
                self.server.shutdown()
                worker.join()

    def test_list_get_search_export_delete(self):
        def run():
            listing = json.loads(self.call("history-list", {"profile": "test-profile"}).read())
            self.assertEqual(listing["sessions"][0]["segments"], 2)
            meeting = json.loads(self.call("history-get",
                                           {"profile": "test-profile", "session": self.session_id}).read())
            self.assertEqual(meeting["session"]["segments"][0]["original"], "Hola presupuesto")
            found = json.loads(self.call("history-search",
                                         {"profile": "test-profile", "term": "presupuesto"}).read())
            self.assertEqual(found["meetings"][0]["session"], self.session_id)
            exported = json.loads(self.call("history-export", {"profile": "test-profile",
                                           "session": self.session_id, "format": "srt"}).read())
            self.assertEqual(exported["filename"], "voxbridge-reunion-%d.srt" % self.session_id)
            self.assertIn("00:00:00,000", exported["content"])
            self.assertIn("Hola presupuesto", exported["content"])
            deleted = json.loads(self.call("history-delete",
                                           {"profile": "test-profile", "session": self.session_id}).read())
            self.assertTrue(deleted["ok"])
            listing = json.loads(self.call("history-list", {"profile": "test-profile"}).read())
            self.assertEqual(listing["sessions"], [])
        self.serve(run)

    def test_endpoints_fail_closed(self):
        def run():
            cases = [
                ("history-list", {"profile": "mal perfil!"}),
                ("history-get", {"profile": "desconocido", "session": self.session_id}),
                ("history-get", {"profile": "test-profile", "session": "1"}),
                ("history-search", {"profile": "test-profile", "term": ""}),
                ("history-export", {"profile": "test-profile", "session": self.session_id,
                                    "format": "pdf"}),
            ]
            for action, payload in cases:
                with self.assertRaises(HTTPError) as context:
                    self.call(action, payload)
                self.assertEqual(context.exception.code, 400, action)
                json.loads(context.exception.read())["error"]
            with self.assertRaises(HTTPError) as context:
                self.call("history-list", {"profile": "test-profile"}, token="wrong-token")
            self.assertEqual(context.exception.code, 403)
            # An unknown profile is guided to enrollment, never to transcript access.
            with self.assertRaises(HTTPError) as context:
                self.call("history-get", {"profile": "desconocido", "session": 1})
            self.assertIn("enroll", json.loads(context.exception.read())["error"])
        self.serve(run)

    def test_missing_history_guides_to_enrollment(self):
        missing = Path(self.tmp.name) / "absent.sqlite"

        def run():
            listing = json.loads(self.call("history-list", {"profile": "test-profile"}).read())
            self.assertEqual(listing["sessions"], [])
            with self.assertRaises(HTTPError) as context:
                self.call("history-get", {"profile": "test-profile", "session": 1})
            self.assertEqual(context.exception.code, 400)
            self.assertIn("historial", json.loads(context.exception.read())["error"])
        self.serve(run, db=missing)


if __name__ == "__main__":
    unittest.main()