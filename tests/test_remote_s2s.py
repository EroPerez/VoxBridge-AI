import base64
import importlib.util
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import unittest
from unittest.mock import patch
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from voxbridge.model_studio import (save_server_profile, server_profiles, delete_server_profile,
                                    inventory)
from voxbridge.pipeline import NO_ORIGINAL, Route, process, process_stream
from voxbridge import history
from voxbridge.providers import Cloud, ProviderError, load_providers, wav_bytes


class Handler(BaseHTTPRequestHandler):
    seen = []

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.seen.append(self.path)
        if self.path.startswith("/api/s2st"):
            return self.seamless()
        speech = "speech-to-speech" in self.path
        if speech:
            out = io.BytesIO()
            with wave.open(out, "wb") as audio:
                audio.setnchannels(1)
                audio.setsampwidth(2)
                audio.setframerate(16000)
                audio.writeframes(b"\x01\x00" * 1600)
            body = out.getvalue()
        else:
            body = json.dumps({"text": "hello"}).encode()
        self.send_response(200)
        if speech:
            self.send_header("X-Text", "hello%20there")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    failure = None

    def seamless(self):
        status, reply = 200, {"source_text": "hola", "translated_text": "hello",
                              "audio_base64": base64.b64encode(wav_bytes(b"\1\0" * 1600)).decode()}
        if self.failure:
            status, reply = 502, {"error": self.failure, "code": "engine_error"}
        body = json.dumps(reply).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class SpeechServerTests(unittest.TestCase):
    def setUp(self):
        Handler.seen.clear()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "configs").mkdir()
        self.url = "http://127.0.0.1:%d" % self.server.server_port

    def create(self, **changes):
        data = dict(kind="s2st", name="Local S2ST", base_url=self.url, transcripts=False, **changes)
        return save_server_profile(self.root, data)["config"]

    def providers(self):
        return load_providers(self.root / "configs" / (self.create() + ".json"))

    def test_one_server_covers_the_whole_route(self):
        original, translated, audio = process(self.providers(), b"\0\0" * 1600, Route("es", "en", "translate"))
        self.assertEqual((original, translated), (NO_ORIGINAL, "hello there"))
        self.assertEqual(len(audio), 3200)
        self.assertEqual(Handler.seen, ["/v1/audio/speech-to-speech?language=eng&speaker=0"])

    def test_captions_use_the_text_endpoint_and_stream(self):
        providers = self.providers()
        route = Route("es", "en", "captions")
        self.assertEqual(process(providers, b"\0\0", route), (NO_ORIGINAL, "hello", b""))
        self.assertEqual(list(process_stream(providers, b"\0\0", route)), [(NO_ORIGINAL, "hello", None)])
        self.assertEqual(Handler.seen[0], "/v1/audio/translations?language=eng")

    def test_seamless_driver_format_reports_the_original(self):
        name = self.create(format="seamless-driver")
        providers = load_providers(self.root / "configs" / (name + ".json"))
        original, translated, audio = process(providers, b"\0\0" * 1600, Route("es", "en", "translate"))
        self.assertEqual((original, translated, len(audio)), ("hola", "hello", 3200))
        self.assertEqual(Handler.seen, ["/api/s2st?source_lang=spa&target_lang=eng"])
        self.assertEqual(process(providers, b"\0\0", Route("es", "en", "captions")), ("hola", "hello", b""))
        self.assertEqual([p["format"] for p in server_profiles(self.root)], ["seamless-driver"])

    def test_seamless_driver_silence_is_not_a_failure(self):
        providers = load_providers(self.root / "configs" / (self.create(format="seamless-driver") + ".json"))
        route = Route("es", "en", "translate")
        with patch.object(Handler, "failure", "No se reconoció ninguna palabra."):
            self.assertEqual(process(providers, b"\0\0", route), ("", "", b""))
        with patch.object(Handler, "failure", "motor roto"), self.assertRaisesRegex(ProviderError, "HTTP 502"):
            process(providers, b"\0\0", route)

    def import_recording(self, **spec):
        providers = load_providers(self.root / "configs" / (self.create(**spec) + ".json"))
        providers.asr = SimpleNamespace(transcribe=lambda pcm, language: "hola")
        recording = self.root / "meeting.wav"
        recording.write_bytes(wav_bytes(b"\0\0" * 1600))
        sessions = []
        store = SimpleNamespace(add_session=lambda *args, **_: sessions.append(args) or "id")
        args = SimpleNamespace(source="es", target="en", config=None, retention_days=1)
        with patch("voxbridge.providers.decode_audio", return_value=b"\0\0" * 1600):
            result = history.transcribe_file(store, [providers], recording, args)
        return result, sessions

    def test_meeting_import_uses_the_speech_server(self):
        for wire in ("gufo-s2st", "seamless-driver"):
            result, sessions = self.import_recording(format=wire)
            self.assertNotIn("error", result, wire)
            self.assertIsInstance(sessions[0][2][0]["translated"], str)

    def test_meeting_import_refuses_the_realtime_format(self):
        result, sessions = self.import_recording(format="openai-realtime")
        self.assertIn("cannot translate recordings", result["error"])
        self.assertEqual(sessions, [])

    def test_unknown_format_is_rejected(self):
        with self.assertRaises(ValueError):
            self.create(format="other")

    def test_normalize_needs_local_stages(self):
        with self.assertRaises(ProviderError):
            process(self.providers(), b"\0\0", Route("en", "en", "normalize"))

    def test_server_off_this_machine_requires_hybrid_and_https(self):
        with self.assertRaises(ValueError):
            save_server_profile(self.root, dict(kind="s2st", base_url="http://speech.example.com"))
        name = save_server_profile(self.root, dict(kind="s2st", base_url="https://speech.example.com"))["config"]
        cfg = json.loads((self.root / "configs" / (name + ".json")).read_text())
        self.assertEqual(cfg["profile"], "hybrid")

    def test_profiles_can_be_listed_edited_and_deleted(self):
        name = self.create()
        self.assertEqual(self.create(id=name, speaker=3), name)
        self.assertEqual([(p["id"], p["speaker"]) for p in server_profiles(self.root)], [(name, 3)])
        self.assertNotEqual(self.create(), name)
        delete_server_profile(self.root, name)
        self.assertEqual(len(server_profiles(self.root)), 1)
        for bad in ("local.example", "server-../x", None):
            with self.assertRaises(ValueError):
                delete_server_profile(self.root, bad)

    def test_non_ascii_names_stay_listed(self):
        name = save_server_profile(self.root, dict(kind="s2st", name="\u0130stanbul", base_url=self.url))["config"]
        self.assertEqual([p["id"] for p in server_profiles(self.root)], [name])

    def test_ipv6_loopback_is_local(self):
        name = save_server_profile(self.root, dict(kind="s2st", base_url="http://[::1]:8095"))["config"]
        cfg = json.loads((self.root / "configs" / (name + ".json")).read_text())
        self.assertEqual(cfg["profile"], "local")

    def test_server_without_local_stages_requires_no_local_model(self):
        name = self.create()
        entry = next(m for m in inventory(self.root, {name: "configs/%s.json" % name}) if m["id"] == name)
        self.assertEqual(entry["missing"], [])

    @unittest.skipUnless(importlib.util.find_spec("openai"), "optional openai SDK not installed")
    def test_sdk_responses_are_size_limited(self):
        providers_config = {"provider": "openai-compatible", "asr": True, "base_url": self.url + "/v1"}
        with patch.dict(os.environ, {"VOXBRIDGE_CLOUD_API_KEY": "test-key"}):
            cloud = Cloud(providers_config)
            self.assertEqual(cloud.transcribe(b"\0\0" * 160, "en"), "hello")
            with patch("voxbridge.providers.MAX_CLOUD_RESPONSE", 4), self.assertRaises(Exception):
                cloud.transcribe(b"\0\0" * 160, "en")

    def test_key_field_takes_a_variable_name_only(self):
        with self.assertRaises(ValueError):
            self.create(api_key_env="sk-not-a-name")


if __name__ == "__main__":
    unittest.main()
