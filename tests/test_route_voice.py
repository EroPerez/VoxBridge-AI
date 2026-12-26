"""The cloned voice stays on the outgoing route; incoming uses a neutral voice.

Covers the Route direction flag, the pipeline voice selection, the neutral
piper assembly for clone profiles and the clone profile config carrying the
standard piper voices.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from voxbridge.pipeline import Route, process, process_stream, route_tts
from voxbridge.providers import Providers, load_providers


class CloneTTS:
    def __init__(self):
        self.calls = []

    def speak(self, text, language):
        self.calls.append(text)
        return b"\x01\x00" * 8


def fake_providers():
    p = Providers(Mock(), Mock(), CloneTTS())
    p.asr.transcribe.return_value = "Hola"
    p.translator.translate.return_value = "Hello"
    p.tts_neutral = CloneTTS()
    return p


class RouteVoiceSelectionTest(unittest.TestCase):
    def test_outgoing_route_synthesizes_with_the_clone(self):
        p = fake_providers()
        route = Route("es", "en", "translate")
        self.assertIs(route_tts(p, route), p.tts)
        process(p, bytes(640), route)
        self.assertEqual(p.tts.calls, ["Hello"])
        self.assertEqual(p.tts_neutral.calls, [])

    def test_incoming_route_synthesizes_with_the_neutral_voice(self):
        p = fake_providers()
        route = Route("en", "es", "translate", theirs=True)
        self.assertIs(route_tts(p, route), p.tts_neutral)
        events = list(process_stream(p, bytes(640), route))
        self.assertTrue(events)
        self.assertEqual(p.tts_neutral.calls, ["Hello"])
        self.assertEqual(p.tts.calls, [])

    def test_incoming_falls_back_to_the_single_voice_without_neutral(self):
        p = fake_providers()
        p.tts_neutral = None
        route = Route("en", "es", "translate", theirs=True)
        self.assertIs(route_tts(p, route), p.tts)
        list(process(p, bytes(640), route))
        self.assertEqual(p.tts.calls, ["Hello"])

    def test_route_direction_defaults_to_outgoing(self):
        self.assertIs(Route("es", "en", "translate").theirs, False)


class CloneProfileNeutralVoiceTest(unittest.TestCase):
    def clone_config(self, tmp, voices):
        cfg = {"profile": "local",
               "tts": {"provider": "neutts", "model": "../models/neutts",
                       "reference_wav": "ref.wav", "reference_transcript": "hola",
                       "consent": "own_or_authorized_voice"}}
        if voices is not None:
            cfg["tts"]["voices"] = voices
        path = Path(tmp) / "clone-test.json"
        path.write_text(json.dumps(cfg))
        return path

    def test_voices_present_build_the_neutral_piper(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "en.onnx").write_bytes(b"x")
            cfg = self.clone_config(tmp, {"en": "en.onnx", "es": "missing.onnx"})
            with patch("voxbridge.providers.VoiceClone") as clone, \
                 patch("voxbridge.providers.Piper") as piper:
                p = load_providers(cfg, False, ("tts",))
            clone.assert_called_once()
            self.assertEqual(piper.call_args[0][0], {"en": "en.onnx"})
            self.assertIs(p.tts_neutral, piper.return_value)

    def test_missing_voices_keep_the_single_clone_voice(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self.clone_config(tmp, None)
            with patch("voxbridge.providers.VoiceClone"), \
                 patch("voxbridge.providers.Piper") as piper:
                p = load_providers(cfg, False, ("tts",))
            piper.assert_not_called()
            self.assertIsNone(p.tts_neutral)

    def test_voices_without_files_are_not_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self.clone_config(tmp, {"en": "absent.onnx"})
            with patch("voxbridge.providers.VoiceClone"), \
                 patch("voxbridge.providers.Piper") as piper:
                p = load_providers(cfg, False, ("tts",))
            piper.assert_not_called()
            self.assertIsNone(p.tts_neutral)


class CloneProfileConfigTest(unittest.TestCase):
    def test_created_profiles_carry_the_neutral_voices(self):
        from voxbridge.model_studio import create_clone_profile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "configs").mkdir()
            ref = root / "sample.wav"
            ref.write_bytes(b"RIFF-fake")
            result = create_clone_profile(root, {"name": "Mi Voz", "reference": str(ref),
                                                 "consent": True,
                                                 "reference_transcript": "Hola, esto es una muestra."})
            cfg = json.loads(Path(result["path"]).read_text())
            voices = cfg["tts"]["voices"]
            self.assertEqual(voices["en"], "../models/en_US-lessac-medium.onnx")
            self.assertEqual(voices["es"], "../models/es_ES-sharvard-medium.onnx")


if __name__ == "__main__":
    unittest.main()