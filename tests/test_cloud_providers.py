"""Cloud provider configuration: schema, base-url rules and fail-closed key resolution."""
import os
import sys
import types
import unittest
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
        for bad in ({**good, "provider": "gemini"},
                    {**good, "base_url": "http://evil.example/v1"},
                    {**good, "asr_model": ""},
                    {**good, "api_key_env": "lower-case"},
                    {key: value for key, value in good.items() if key != "provider"},
                    "string"):
            with self.subTest(bad=bad):
                self.assertFalse(valid("cloud", bad, {}))

    def test_base_url_rules(self):
        self.assertEqual(providers.cloud_base_url({}), "https://api.openai.com/v1")
        self.assertEqual(
            providers.cloud_base_url({"provider": "openai-compatible", "base_url": "https://gw.example/v1/"}),
            "https://gw.example/v1")
        for bad in ({"provider": "gemini"},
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

    def test_cloud_client_uses_configured_base_url_and_key(self):
        captured = {}

        class FakeOpenAI:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        module = types.ModuleType("openai")
        module.OpenAI = FakeOpenAI
        with patch.dict(sys.modules, {"openai": module}), \
                patch("voxbridge.voice_vault.trusted_keyring", return_value=FakeRing("ring-key")):
            cloud = providers.Cloud({"provider": "openai-compatible", "base_url": "https://gw.example/v1"})
        self.assertIsInstance(cloud.client, FakeOpenAI)
        self.assertEqual(captured["base_url"], "https://gw.example/v1")
        self.assertEqual(captured["api_key"], "ring-key")
        self.assertEqual(captured["max_retries"], 0)


if __name__ == "__main__":
    unittest.main()