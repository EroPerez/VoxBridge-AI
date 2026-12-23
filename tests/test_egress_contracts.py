"""Contract tests: local processing never reaches outside the machine.

The guard blocks non-loopback socket connections in-process; loopback stays
available because Hex and Studio are local-only services by design. Subprocess
egress (FFmpeg, Hex CLI) is out of scope here and covered by the strict
network-namespace launcher instead.
"""
import json
import os
import socket
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from voxbridge import __main__ as cli
from voxbridge.pipeline import Route, process
from voxbridge.providers import (ProviderError, Providers, load_providers, CLOUD_PROVIDERS,
                                 CLOUD_DEFAULTS, Cloud)

ROOT = Path(__file__).resolve().parents[1]
EXTERNAL = ("192.0.2.1", 443)  # TEST-NET-1: no DNS resolution needed


def flite_available():
    import shutil
    import subprocess
    import sys
    if not sys.platform.startswith("linux") or not hasattr(__import__("os"), "memfd_create"):
        return False
    if not shutil.which("ffmpeg"):
        return False
    filters = subprocess.run(["ffmpeg", "-hide_banner", "-filters"],
                             capture_output=True, text=True).stdout
    return " flite " in filters


class EgressGuard:
    """Records and blocks non-loopback socket connections."""

    def __init__(self):
        self.attempts = []

    def _is_loopback(self, address):
        host = address[0] if isinstance(address, tuple) else str(address)
        return host in ("127.0.0.1", "::1", "localhost")

    def __enter__(self):
        originals = {"connect": socket.socket.connect,
                     "connect_ex": socket.socket.connect_ex,
                     "create_connection": socket.create_connection}

        def connect(sock, address, *args, **kwargs):
            if not self._is_loopback(address):
                self.attempts.append(address)
                raise OSError("Egress blocked by test guard")
            return originals["connect"](sock, address, *args, **kwargs)

        def connect_ex(sock, address, *args, **kwargs):
            if not self._is_loopback(address):
                self.attempts.append(address)
                raise OSError("Egress blocked by test guard")
            return originals["connect_ex"](sock, address, *args, **kwargs)

        def create_connection(address, *args, **kwargs):
            if not self._is_loopback(address):
                self.attempts.append(address)
                raise OSError("Egress blocked by test guard")
            return originals["create_connection"](address, *args, **kwargs)

        self._patches = [patch.object(socket.socket, "connect", connect),
                         patch.object(socket.socket, "connect_ex", connect_ex),
                         patch.object(socket, "create_connection", create_connection)]
        for item in self._patches:
            item.start()
        return self

    def __exit__(self, *exc):
        for item in self._patches:
            item.stop()


class EgressContractTest(unittest.TestCase):
    def test_guard_blocks_external_and_keeps_loopback(self):
        with EgressGuard() as guard:
            with self.assertRaises(OSError):
                socket.create_connection(EXTERNAL, timeout=1)
            self.assertEqual(guard.attempts, [EXTERNAL])
            server = socket.socket()
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            try:
                client = socket.create_connection(("127.0.0.1", server.getsockname()[1]), timeout=2)
                client.close()
                accepted, _ = server.accept()
                accepted.close()
            finally:
                server.close()
            self.assertEqual(guard.attempts, [EXTERNAL])

    def test_local_phrase_processing_makes_no_connections(self):
        providers = Providers(Mock(), Mock(), Mock())
        providers.asr.transcribe.return_value = "Hola"
        providers.translator.translate.return_value = "Hello"
        providers.tts.speak.return_value = bytes(640)
        with EgressGuard() as guard:
            original, translated, chunk = process(providers, bytes(640), Route("es", "en", "translate"))
        self.assertEqual((original, translated, chunk), ("Hola", "Hello", bytes(640)))
        self.assertEqual(guard.attempts, [])

    @unittest.skipUnless(flite_available(), "requires Linux FFmpeg with Flite")
    def test_local_cli_synthesis_makes_no_connections(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "spoken.wav"
            with EgressGuard() as guard:
                status = cli.main(["speak", "--config", str(ROOT / "configs/flite-en.json"),
                                   "--text", "I have no blockers today.", "--target", "en",
                                   "--output", str(output)])
            self.assertEqual(status, 0)
            self.assertGreater(output.stat().st_size, 100)
            self.assertEqual(guard.attempts, [])

    def test_cloud_profile_is_rejected_before_any_connection(self):
        with EgressGuard() as guard:
            with self.assertRaises(ProviderError):
                load_providers(ROOT / "configs/cloud.example.json", False, ("asr",))
        self.assertEqual(guard.attempts, [])

    def test_cloud_provider_init_never_connects(self):
        # Constructing a provider only resolves the key from keyring/env; the
        # first packet must belong to an explicit transcribe/translate call.
        fake = types.ModuleType("openai")
        fake.OpenAI = lambda **kwargs: None
        fake.DefaultHttpxClient = dict
        with tempfile.TemporaryDirectory() as tmp:
            for provider, base in CLOUD_PROVIDERS.items():
                cfg = dict(CLOUD_DEFAULTS, provider=provider, base_url=base or "https://gw.example/v1")
                env = {cfg["api_key_env"]: "test-key", "VOXBRIDGE_CLOUD_API_KEY": "test-key"}
                modules = {"openai": fake} if provider.startswith("openai") else {}
                with self.subTest(provider=provider), EgressGuard() as guard, \
                        patch("voxbridge.voice_vault.trusted_keyring", side_effect=ValueError), \
                        patch.dict(os.environ, env, clear=False), patch.dict(sys.modules, modules):
                    Cloud(cfg)
                self.assertEqual(guard.attempts, [])

    def test_hybrid_consent_is_required_for_every_provider(self):
        with tempfile.TemporaryDirectory() as tmp:
            for provider in CLOUD_PROVIDERS:
                config = Path(tmp) / (provider + ".json")
                config.write_text(json.dumps({"profile": "hybrid", "cloud": {"asr": True, "translation": True}}))
                with self.subTest(provider=provider), EgressGuard() as guard:
                    with self.assertRaises(ProviderError):
                        load_providers(config, False, ("asr",))
                self.assertEqual(guard.attempts, [])


if __name__ == "__main__":
    unittest.main()