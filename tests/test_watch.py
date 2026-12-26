"""Contract tests for the opt-in watched-folder importer (F5-07)."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from voxbridge.history import HistoryStore, main

PASSPHRASE = "a-long-random-test-passphrase"


class FakeRing:
    store = {}

    def get_password(self, service, profile):
        return self.store.get((service, profile))

    def set_password(self, service, profile, secret):
        self.store[(service, profile)] = secret

    def delete_password(self, service, profile):
        self.store.pop((service, profile), None)


class FakeASR:
    def transcribe(self, pcm, language):
        return "Hola desde la carpeta"


class FakeProviders:
    def __init__(self):
        self.asr = FakeASR()
        self.translator = None
        self.tts = None
        self.s2s = None
        self.fillers = None


class WatchFoldersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = self.root / "meetings.sqlite"
        self.key = self.root / "key.txt"
        self.key.write_text(PASSPHRASE)
        self.watched = self.root / "inbox"
        self.watched.mkdir()
        self.write_recording(self.watched / "old.wav")
        self.providers = FakeProviders()
        self.base = ["--db", str(self.db), "--passphrase-file", str(self.key),
                     "--config", "unused.json", "--source", "es"]

    def tearDown(self):
        self.tmp.cleanup()

    def write_recording(self, path, size=8):
        path.write_bytes(b"RIFF-fake"[:size] if size <= 8 else b"x" * size)

    def run_watch(self, *extra, providers=None, sleep=None):
        with patch("voxbridge.providers.load_providers", return_value=providers or self.providers) as loader, \
             patch("voxbridge.providers.decode_audio", return_value=b"\x00\x00"), \
             patch("voxbridge.watch_folders.time.sleep", side_effect=sleep), \
             contextlib.redirect_stdout(io.StringIO()) as out, \
             contextlib.redirect_stderr(io.StringIO()) as err:
            code = main(["watch", *self.base, "--dir", str(self.watched), *extra])
        return code, [json.loads(line) for line in out.getvalue().splitlines() if line.strip()], err.getvalue(), loader

    def sessions(self):
        store = HistoryStore(self.db, PASSPHRASE)
        try:
            return store.list_sessions()
        finally:
            store.close()

    def test_once_imports_present_files_without_network(self):
        code, results, err, loader = self.run_watch("--once")
        self.assertEqual(code, 0)
        self.assertEqual([result["session"] for result in results], [1])
        self.assertEqual(results[0]["target"], "es")
        self.assertEqual(len(self.sessions()), 1)
        # Import consent gates hold: providers load without cloud permission.
        self.assertIs(loader.call_args[0][1], False)
        self.assertNotIn("Watching", err)

    def test_poll_baselines_then_imports_only_new_stable_files(self):
        calls = {"n": 0}

        def fake_sleep(seconds):
            calls["n"] += 1
            if calls["n"] == 1:
                self.write_recording(self.watched / "new.wav")
            if calls["n"] >= 3:
                raise KeyboardInterrupt()

        code, results, err, _ = self.run_watch(sleep=fake_sleep)
        self.assertEqual(code, 0)
        self.assertEqual(sorted(Path(result["file"]).name for result in results), ["new.wav", "old.wav"])
        self.assertEqual(len(self.sessions()), 2)
        self.assertIn("baselined", err)
        self.assertIn("Watch stopped.", err)

    def test_once_respects_the_per_cycle_cap(self):
        self.write_recording(self.watched / "second.wav")
        self.write_recording(self.watched / "third.wav")
        code, results, err, _ = self.run_watch("--once", "--max-files", "2")
        self.assertEqual(code, 0)
        self.assertEqual(len(results), 2)
        self.assertIn("--max-files cap of 2", err)

    def test_scan_skips_hidden_nonaudio_and_oversized_files(self):
        from voxbridge.watch_folders import scan_directory
        (self.watched / ".secret.wav").write_bytes(b"RIFF-fake")
        (self.watched / "notes.txt").write_text("hola")
        (self.watched / "folder.wav").mkdir()
        outside = self.root / "outside.wav"
        self.write_recording(outside)
        os.symlink(outside, self.watched / "escape.wav")
        self.assertEqual([path.name for path, _ in scan_directory(self.watched, 8)], ["old.wav"])
        self.assertEqual(scan_directory(self.watched, 4), [])
        self.assertEqual(scan_directory(self.root / "absent", 1024), [])

    def test_missing_keyring_profile_fails_closed(self):
        with patch("voxbridge.voice_vault.trusted_keyring", return_value=FakeRing()), \
             contextlib.redirect_stdout(io.StringIO()) as out, \
             contextlib.redirect_stderr(io.StringIO()) as err:
            code = main(["watch", "--db", str(self.db), "--keyring-profile", "missing",
                         "--config", "unused.json", "--source", "es", "--once",
                         "--dir", str(self.watched)])
        self.assertEqual(code, 1)
        self.assertIn("enroll", err.getvalue())
        self.assertEqual(out.getvalue(), "")
        self.assertFalse(self.db.exists())

    def test_invalid_watch_arguments_are_guidance_not_tracebacks(self):
        cases = [("--dir", str(self.root / "absent")), ("--once", "--max-files", "0"),
                 ("--once", "--max-size", "0"), ("--interval", "0")]
        for extra in cases:
            with contextlib.redirect_stderr(io.StringIO()) as err:
                code = main(["watch", *self.base, "--dir", str(self.watched), *extra])
            self.assertEqual(code, 1, extra)
            self.assertIn("Watch", err.getvalue(), extra)


if __name__ == "__main__":
    unittest.main()