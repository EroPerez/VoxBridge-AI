import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from voxbridge.history import HistoryStore
from voxbridge.providers import ProviderError
from voxbridge.summarize import DEFAULT_PROMPT, load_profile, main, resolve_profile, summarize_text

PASSPHRASE = "a-long-random-test-passphrase"
LOCAL_PROFILE = {"provider": "openai-compatible", "base_url": "http://localhost:11434/v1",
                 "model": "llama3.1"}


class ResolveProfileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_local_loopback_is_local_by_default(self):
        with patch.dict(os.environ, {}, clear=True):
            resolved = resolve_profile(LOCAL_PROFILE, self.base)
        self.assertTrue(resolved["local"])
        self.assertEqual(resolved["url"], "http://localhost:11434/v1/chat/completions")
        self.assertEqual(resolved["system"], DEFAULT_PROMPT)
        self.assertEqual(resolved["headers"]["Authorization"], "Bearer not-needed")

    def test_remote_requires_explicit_cloud_permission(self):
        cfg = {"provider": "openai", "model": "gpt-4.1-mini"}
        with self.assertRaises(ProviderError):
            resolve_profile(cfg, self.base)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test"}, clear=True):
            resolved = resolve_profile(cfg, self.base, allow_cloud=True)
        self.assertFalse(resolved["local"])
        self.assertEqual(resolved["url"], "https://api.openai.com/v1/chat/completions")
        self.assertEqual(resolved["headers"]["Authorization"], "Bearer sk-test")

    def test_validation_failures(self):
        with self.assertRaises(ProviderError):
            resolve_profile({"provider": "anthropic", "model": "x"}, self.base)
        with self.assertRaises(ValueError):
            resolve_profile({"provider": "openai-compatible", "base_url": "http://localhost:1/v1"},
                            self.base)
        with self.assertRaises(ProviderError):
            resolve_profile({"provider": "openai-compatible", "model": "x"}, self.base)
        # Non-HTTPS remote URLs are rejected before the consent gate.
        with self.assertRaises(ProviderError):
            resolve_profile({"provider": "openai", "base_url": "http://example.com/v1", "model": "x"},
                            self.base, allow_cloud=True)
        with self.assertRaises(ValueError):
            resolve_profile({"provider": "openai-compatible", "base_url": "http://localhost:1/v1",
                             "model": "m", "prompt": 5}, self.base)

    def test_vendor_key_never_leaks_to_other_origins(self):
        env = {"OPENAI_API_KEY": "sk-vendor", "VOXBRIDGE_CLOUD_API_KEY": "vb-key"}
        with patch.dict(os.environ, env, clear=True):
            resolved = resolve_profile(LOCAL_PROFILE, self.base)
        self.assertEqual(resolved["headers"]["Authorization"], "Bearer vb-key")
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ProviderError):
                resolve_profile({"provider": "openai", "model": "m"}, self.base, allow_cloud=True)

    def test_custom_prompts(self):
        inline = resolve_profile(dict(LOCAL_PROFILE, prompt="Resume en español."), self.base)
        self.assertEqual(inline["system"], "Resume en español.")
        (self.base / "prompt.md").write_text("Summarize kindly.", encoding="utf-8")
        from_file = resolve_profile(dict(LOCAL_PROFILE, prompt_file="prompt.md"), self.base)
        self.assertEqual(from_file["system"], "Summarize kindly.")
        with self.assertRaises(ValueError):
            resolve_profile(dict(LOCAL_PROFILE, prompt_file="nope.md"), self.base)

    def test_load_profile_bounds(self):
        path = self.base / "profile.json"
        path.write_text(json.dumps(LOCAL_PROFILE), encoding="utf-8")
        profile, base = load_profile(str(path))
        self.assertEqual(profile["model"], "llama3.1")
        self.assertEqual(base, self.base.resolve())
        with self.assertRaises(ValueError):
            load_profile(str(self.base / "missing.json"))
        big = self.base / "big.json"
        big.write_text(" " * (65 * 1024), encoding="utf-8")
        with self.assertRaises(ValueError):
            load_profile(str(big))


class SummarizeTextTest(unittest.TestCase):
    def setUp(self):
        self.resolved = {"url": "http://localhost:1/v1/chat/completions", "model": "m",
                         "system": "sys", "headers": {"Authorization": "Bearer not-needed"},
                         "local": True}

    def test_payload_and_response(self):
        seen = {}

        def fake_http(url, headers, payload):
            seen.update(url=url, headers=headers, payload=payload)
            return {"choices": [{"message": {"content": "  Resumen listo  "}}]}

        result = summarize_text("transcript", self.resolved, http=fake_http)
        self.assertEqual(result["summary"], "Resumen listo")
        self.assertFalse(result["truncated"])
        self.assertTrue(result["local"])
        self.assertEqual(seen["url"], self.resolved["url"])
        self.assertEqual(seen["headers"], self.resolved["headers"])
        self.assertEqual(seen["payload"]["messages"],
                         [{"role": "system", "content": "sys"},
                          {"role": "user", "content": "transcript"}])

    def test_bad_responses_fail_closed(self):
        for bad in ({}, {"choices": []}, {"choices": [{"message": {}}]},
                    {"choices": [{"message": {"content": "   "}}]}, None, "text"):
            with self.assertRaises(ProviderError):
                summarize_text("t", self.resolved, http=lambda *args: bad)
        with self.assertRaises(ValueError):
            summarize_text("   ", self.resolved, http=lambda *args: {})

    def test_truncation_is_visible_and_bounded(self):
        result = summarize_text("x" * 100001, self.resolved,
                                http=lambda *args: {"choices": [{"message": {"content": "ok"}}]})
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["summary"]), 2)
        with self.assertRaises(ProviderError):
            summarize_text("t", self.resolved,
                           http=lambda *args: {"choices": [{"message": {"content": "y" * 20001}}]})


class SummarizeCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.db = root / "meetings.sqlite"
        self.key = root / "key.txt"
        self.key.write_text(PASSPHRASE, encoding="utf-8")
        self.profile = root / "profile.json"
        self.profile.write_text(json.dumps(LOCAL_PROFILE), encoding="utf-8")
        store = HistoryStore(self.db, PASSPHRASE)
        self.session_id = store.add_session(
            "es", "en",
            [{"channel": 0, "original": "Hola, ¿cómo estás?", "translated": "Hello, how are you?",
              "time": "2026-12-26T10:00:00+00:00"}],
            started=datetime(2026, 12, 26, 10, tzinfo=timezone.utc))
        store.close()
        self.base_args = ["--db", str(self.db), "--passphrase-file", str(self.key),
                          "--profile", str(self.profile)]

    def tearDown(self):
        self.tmp.cleanup()

    def test_cli_summarizes_saves_and_never_overwrites(self):
        out = Path(self.tmp.name) / "summary.md"
        payload = {"choices": [{"message": {"content": "Resumen de la reunión"}}]}
        with patch("voxbridge.summarize.cloud_http_json", return_value=payload) as fake:
            with contextlib.redirect_stdout(io.StringIO()) as stdout:
                code = main(["--session", str(self.session_id), *self.base_args, "--output", str(out)])
            self.assertEqual(code, 0)
            self.assertIn("Resumen de la reunión", stdout.getvalue())
            self.assertEqual(out.read_text(encoding="utf-8"), "Resumen de la reunión")
            self.assertEqual(fake.call_count, 1)
            # The stored transcript is what the model receives.
            sent = fake.call_args.args[2]["messages"][1]["content"]
            self.assertIn("Hola, ¿cómo estás?", sent)
            # An existing destination is refused before any model call.
            with contextlib.redirect_stdout(io.StringIO()), \
                 contextlib.redirect_stderr(io.StringIO()) as errors:
                code = main(["--session", str(self.session_id), *self.base_args, "--output", str(out)])
            self.assertEqual(code, 1)
            self.assertIn("already exists", errors.getvalue())
            self.assertEqual(fake.call_count, 1)

    def test_cli_remote_endpoint_requires_consent(self):
        remote = Path(self.tmp.name) / "remote.json"
        remote.write_text(json.dumps({"provider": "openai", "model": "m"}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
            code = main(["--session", str(self.session_id), "--db", str(self.db),
                         "--passphrase-file", str(self.key), "--profile", str(remote)])
        self.assertEqual(code, 1)
        self.assertIn("allow-cloud", errors.getvalue())

    def test_cli_locked_store_and_missing_profile(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--session", "1", "--profile", str(self.profile),
                                   "--db", str(self.db)]), 1)
            self.assertEqual(main(["--session", "1", "--profile", "/nonexistent.json",
                                   "--db", str(self.db), "--passphrase-file", str(self.key)]), 1)


if __name__ == "__main__":
    unittest.main()
