"""Cloud provider configuration: schema, base-url rules and fail-closed key resolution."""
import base64
import io
import json
import os
import sys
import threading
import types
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import voxbridge.providers as providers
from voxbridge.model_studio import valid


class FakeRing:
    def __init__(self, secret=None):
        self.secret = secret
        self.saved = None

    def get_password(self, service, user):
        return self.secret

    def set_password(self, service, user, key):
        self.saved = key

    def delete_password(self, service, user):
        self.secret = None


class CloudProviderConfigTest(unittest.TestCase):
    def test_schema_accepts_and_rejects(self):
        good = dict(providers.CLOUD_DEFAULTS)
        self.assertTrue(valid("cloud", good, {}))
        self.assertTrue(valid("cloud", {**good, "base_url": "http://127.0.0.1:8080/v1"}, {}))
        self.assertTrue(valid("cloud", {**good, "provider": "openai-compatible", "base_url": "https://gw.example/v1"}, {}))
        for bad in ({**good, "provider": "claude"},
                    {**good, "base_url": "http://evil.example/v1"},
                    {**good, "asr_model": ""},
                    {**good, "api_key_env": "lower-case"},
                    {key: value for key, value in good.items() if key != "provider"},
                    "string"):
            with self.subTest(bad=bad):
                self.assertFalse(valid("cloud", bad, {}))

    def test_base_url_rules(self):
        self.assertEqual(providers.cloud_base_url({}), "https://api.openai.com/v1")
        self.assertEqual(providers.cloud_base_url({"provider": "anthropic"}), "https://api.anthropic.com/v1")
        self.assertEqual(providers.cloud_base_url({"provider": "gemini"}), "https://generativelanguage.googleapis.com/v1beta")
        self.assertEqual(
            providers.cloud_base_url({"provider": "openai-compatible", "base_url": "https://gw.example/v1/"}),
            "https://gw.example/v1")
        for bad in ({"provider": "claude"},
                    {"provider": "openai-compatible"},
                    {"provider": "openai-compatible", "base_url": "http://evil.example/v1"}):
            with self.subTest(bad=bad), self.assertRaises(providers.ProviderError):
                providers.cloud_base_url(bad)

    def test_key_resolution_keyring_then_env_then_fail_closed(self):
        cfg = dict(providers.CLOUD_DEFAULTS)
        with patch("voxbridge.voice_vault.trusted_keyring", return_value=FakeRing("ring-key")):
            self.assertEqual(providers.cloud_api_key(cfg), ("ring-key", "keyring"))
        with patch("voxbridge.voice_vault.trusted_keyring", side_effect=ValueError("no vault")), \
                patch.dict(os.environ, {"OPENAI_API_KEY": "env-key"}):
            self.assertEqual(providers.cloud_api_key(cfg), ("env-key", "env"))
        env = dict(os.environ)
        env.pop("OPENAI_API_KEY", None)
        with patch("voxbridge.voice_vault.trusted_keyring", side_effect=ValueError("no vault")), \
                patch.dict(os.environ, env, clear=True):
            with self.assertRaises(providers.ProviderError):
                providers.cloud_api_key(cfg)

    def test_base_url_validation_uses_exact_hostname(self):
        for url in ("http://localhost/v1", "http://localhost:8080/v1",
                    "http://127.0.0.1:8080/v1", "https://gw.example/v1"):
            cfg = {**providers.CLOUD_DEFAULTS, "base_url": url}
            with self.subTest(url=url):
                self.assertTrue(providers.cloud_config_valid(cfg))
                self.assertEqual(providers.cloud_base_url(cfg), url)
        for url in ("http://localhost.evil.com/v1", "http://127.0.0.1.attacker.tld/v1",
                    "http://localhost@evil.example/v1", "http://127.0.0.1@evil.example/v1",
                    "http://evil.example/v1", "ftp://localhost/v1", "https://",
                    "https://user@gw.example/v1", "https://gw.example/v1?query=1",
                    "https://gw.example/v1#fragment", "http://[localhost",
                    "http://localhost:invalid/v1", "http://localhost:65536/v1"):
            cfg = {**providers.CLOUD_DEFAULTS, "base_url": url}
            with self.subTest(url=url):
                self.assertFalse(providers.cloud_config_valid(cfg))
                with self.assertRaises(providers.ProviderError):
                    providers.cloud_base_url(cfg)

    def test_cloud_client_uses_configured_base_url_and_key(self):
        captured = {}

        class FakeOpenAI:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        module = types.ModuleType("openai")
        module.OpenAI = FakeOpenAI
        module.DefaultHttpxClient = dict
        with patch.dict(sys.modules, {"openai": module}), \
                patch("voxbridge.voice_vault.trusted_keyring", return_value=FakeRing("ring-key")):
            cloud = providers.Cloud({"provider": "openai-compatible", "base_url": "https://gw.example/v1"})
        self.assertIsInstance(cloud.client, FakeOpenAI)
        self.assertEqual(captured["base_url"], "https://gw.example/v1")
        self.assertEqual(captured["api_key"], "ring-key")
        self.assertEqual(captured["max_retries"], 0)
        self.assertEqual(captured["http_client"]["follow_redirects"], False)
        self.assertTrue(captured["http_client"]["event_hooks"]["response"])

    def test_saved_key_is_bound_to_its_endpoint(self):
        class Ring(FakeRing):
            secrets = {"openai": "official"}

            def get_password(self, service, user):
                return self.secrets.get(user)

        official = dict(providers.CLOUD_DEFAULTS)
        moved = {**official, "base_url": "https://gw.example/v1"}
        with patch("voxbridge.voice_vault.trusted_keyring", return_value=Ring()), \
                patch.dict(os.environ, {"OPENAI_API_KEY": "vendor"}, clear=True):
            self.assertEqual(providers.cloud_api_key(official), ("official", "keyring"))
            with self.assertRaises(providers.ProviderError):
                providers.cloud_api_key(moved)
            with patch.dict(os.environ, {"VOXBRIDGE_CLOUD_API_KEY": "gateway"}):
                self.assertEqual(providers.cloud_api_key(moved), ("gateway", "env"))

    def test_oversized_response_is_rejected(self):
        body = CloudAdapterTest.FakeResponse({"x": "y" * providers.MAX_CLOUD_RESPONSE})
        with patch("voxbridge.providers._CLOUD_OPENER.open", return_value=body):
            with self.assertRaisesRegex(providers.ProviderError, "demasiado grande"):
                providers.cloud_http_json("https://gw.example/v1", {}, {})


class CloudAdapterTest(unittest.TestCase):
    class FakeResponse:
        def __init__(self, payload):
            self.payload = json.dumps(payload).encode()

        def read(self, limit=-1):
            return self.payload if limit < 0 else self.payload[:limit]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def setUp(self):
        self.calls = []

    def record(self, payload):
        def run(request, timeout=None):
            self.calls.append(request)
            assert timeout == providers.CLOUD_TIMEOUT
            return self.FakeResponse(payload)
        return run

    def keys(self, name, value):
        return patch.dict(os.environ, {name: value})

    def test_gemini_translate_and_transcribe_shapes(self):
        with patch("voxbridge.voice_vault.trusted_keyring", side_effect=ValueError), self.keys("GEMINI_API_KEY", "k"):
            cloud = providers.Cloud({"provider": "gemini", "translation_model": "gemini-test", "asr_model": "gemini-test"})
            with patch("voxbridge.providers._CLOUD_OPENER.open", side_effect=self.record(
                    {"candidates": [{"content": {"parts": [{"text": "  hola  "}]}}]})):
                self.assertEqual(cloud.translate("hello", "en", "es"), "hola")
            request = self.calls[-1]
            self.assertTrue(request.full_url.endswith("/models/gemini-test:generateContent"))
            self.assertEqual(request.get_header("X-goog-api-key"), "k")
            self.assertTrue(json.loads(request.data)["contents"][0]["parts"][0]["text"].startswith("Translate from en to es"))
            with patch("voxbridge.providers._CLOUD_OPENER.open", side_effect=self.record(
                    {"candidates": [{"content": {"parts": [{"text": "hi"}]}}]})):
                self.assertEqual(cloud.transcribe(b"\x00\x00" * 160, "es"), "hi")
            body = json.loads(self.calls[-1].data)
            self.assertEqual(body["contents"][0]["parts"][1]["inline_data"]["mime_type"], "audio/wav")
            self.assertTrue(base64.b64decode(body["contents"][0]["parts"][1]["inline_data"]["data"]))

    def test_anthropic_translate_and_asr_refusal(self):
        with patch("voxbridge.voice_vault.trusted_keyring", side_effect=ValueError), self.keys("ANTHROPIC_API_KEY", "k"):
            with self.assertRaisesRegex(providers.ProviderError, "no expone transcripción"):
                providers.Cloud({"provider": "anthropic", "asr": True})
            cloud = providers.Cloud({"provider": "anthropic", "translation_model": "claude-test"})
            with patch("voxbridge.providers._CLOUD_OPENER.open", side_effect=self.record(
                    {"content": [{"type": "text", "text": "hola"}]})):
                self.assertEqual(cloud.translate("hello", "en", "es"), "hola")
            request = self.calls[-1]
            self.assertTrue(request.full_url.endswith("/messages"))
            self.assertEqual(request.get_header("X-api-key"), "k")
            self.assertEqual(request.get_header("Anthropic-version"), "2023-06-01")
            body = json.loads(request.data)
            self.assertEqual(body["model"], "claude-test")
            self.assertEqual(body["max_tokens"], 1500)
            with patch("voxbridge.providers._CLOUD_OPENER.open", side_effect=self.record({"content": "bad"})):
                with self.assertRaisesRegex(providers.ProviderError, "no válida"):
                    cloud.translate("hello", "en", "es")

    def test_http_errors_fail_closed(self):
        with patch("voxbridge.voice_vault.trusted_keyring", side_effect=ValueError), self.keys("GEMINI_API_KEY", "k"):
            cloud = providers.Cloud({"provider": "gemini", "translation_model": "m"})

            def boom(request, timeout=None):
                raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", {}, io.BytesIO(b"slow down"))

            with patch("voxbridge.providers._CLOUD_OPENER.open", side_effect=boom):
                with self.assertRaisesRegex(providers.ProviderError, "429"):
                    cloud.translate("hi", "en", "es")
            with patch("voxbridge.providers._CLOUD_OPENER.open", side_effect=self.record({"candidates": []})):
                with self.assertRaisesRegex(providers.ProviderError, "no válida"):
                    cloud.translate("hi", "en", "es")

    def test_redirects_never_forward_credentials(self):
        hits = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                hits.append(self.path)
                self.send_response(int(self.path[1:]))
                self.send_header("Location", "/stolen")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                hits.append(self.path)
                self.send_error(404)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        for status in (301, 302, 303, 307, 308):
            hits.clear()
            url = "http://127.0.0.1:%d/%d" % (server.server_port, status)
            with self.subTest(status=status):
                with self.assertRaisesRegex(providers.ProviderError, str(status)):
                    providers.cloud_http_json(url, {"x-api-key": "k"}, {})
                self.assertEqual(hits, ["/%d" % status])


if __name__ == "__main__":
    unittest.main()
