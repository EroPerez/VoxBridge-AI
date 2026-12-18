import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from voxbridge.providers import Flite, Piper, ProviderError, load_providers, speed_audio, valid_rate
from voxbridge.python_compat import supported

STATE = {"chunks": (), "text": None, "loaded": None}


class FakeVoice:
    def synthesize(self, text):
        STATE["text"] = text
        return iter(STATE["chunks"])


class FakePiperVoice:
    @classmethod
    def load(cls, model, config_path=None, use_cuda=False):
        STATE["loaded"] = (model, config_path, use_cuda)
        return FakeVoice()


class FakeChunk:
    def __init__(self, data, rate=16000, width=2, channels=1):
        self.sample_width = width
        self.sample_channels = channels
        self.audio_int16_bytes = data
        self.sample_rate = rate


def fake_piper_modules():
    module = types.ModuleType("piper")
    module.PiperVoice = FakePiperVoice
    legacy = types.ModuleType("piper_tts")
    legacy.PiperVoice = FakePiperVoice
    return {"piper": module, "piper_tts": legacy}


@unittest.skipUnless(supported(), "local model stack requires CPython 3.11/3.12")
class PiperStreamingTest(unittest.TestCase):
    def setUp(self):
        STATE.update(chunks=(), text=None, loaded=None)
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        (base / "voice.onnx").write_bytes(b"fixture")
        (base / "voice.onnx.json").write_text("{}")
        with patch.dict(sys.modules, fake_piper_modules()):
            self.piper = Piper({"en": "voice.onnx"}, base)

    def tearDown(self):
        self.tmp.cleanup()

    def test_stream_yields_chunks_and_matches_aggregate(self):
        first, second = b"\x01\x00" * 100, b"\x02\x00" * 100
        STATE["chunks"] = [FakeChunk(first), FakeChunk(second)]
        self.assertEqual(list(self.piper.speak_stream("hi", "en")), [first, second])
        self.assertEqual(STATE["text"], "hi")
        self.assertEqual(self.piper.speak("hi", "en"), first + second)
        model, config, cuda = STATE["loaded"]
        self.assertTrue(model.endswith("voice.onnx"))
        self.assertTrue(config.endswith("voice.onnx.json"))
        self.assertFalse(cuda)

    def test_empty_and_oversized_input_fail_closed(self):
        with self.assertRaises(ProviderError):
            list(self.piper.speak_stream("", "en"))
        with self.assertRaises(ProviderError):
            self.piper.speak("x" * 4001, "en")

    def test_unknown_language_fails_closed(self):
        with self.assertRaisesRegex(ProviderError, "No local voice"):
            list(self.piper.speak_stream("hi", "de"))
        with self.assertRaisesRegex(ProviderError, "No local voice"):
            self.piper.speak("hi", "de")

    def test_unsupported_chunk_format_rejected(self):
        STATE["chunks"] = [FakeChunk(b"\x00\x00", width=4)]
        with self.assertRaisesRegex(ProviderError, "Unsupported Piper format"):
            list(self.piper.speak_stream("hi", "en"))

    def test_output_limit_enforced_during_stream(self):
        STATE["chunks"] = [FakeChunk(bytes(60000)) for _ in range(33)]
        with self.assertRaisesRegex(ProviderError, "exceeds limit"):
            list(self.piper.speak_stream("hi", "en"))
        with self.assertRaisesRegex(ProviderError, "exceeds limit"):
            self.piper.speak("hi", "en")

    def test_no_audio_rejected_by_aggregate(self):
        STATE["chunks"] = []
        self.assertEqual(list(self.piper.speak_stream("hi", "en")), [])
        with self.assertRaisesRegex(ProviderError, "No audio synthesized"):
            self.piper.speak("hi", "en")


@unittest.skipUnless(supported(), "local model stack requires CPython 3.11/3.12")
class PlaybackRateTest(unittest.TestCase):
    def test_rate_validation_fail_closed(self):
        self.assertEqual(valid_rate(1.0), 1.0)
        self.assertEqual(valid_rate(1.25), 1.25)
        for invalid in (0.2, 2.5, "fast", True, None, -1):
            with self.assertRaisesRegex(ProviderError, "between 0.5 and 2.0"):
                valid_rate(invalid)
        with self.assertRaisesRegex(ProviderError, "between 0.5 and 2.0"):
            Flite(rate=0.2)
        with self.assertRaisesRegex(ProviderError, "between 0.5 and 2.0"):
            Piper({"en": "voice.onnx"}, Path("."), rate=3.0)

    def test_speed_audio_bounds_and_passthrough(self):
        raw = b"\x00\x40" * 16000
        self.assertEqual(speed_audio(raw, 1.0), raw)
        with self.assertRaises(ProviderError):
            speed_audio(raw, 9.0)
        with self.assertRaises(ProviderError):
            speed_audio(b"", 1.0)
        with self.assertRaises(ProviderError):
            speed_audio(b"\x01", 1.0)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required for atempo")
    def test_speed_audio_stretches_duration_preserving_bounds(self):
        raw = b"\x00\x40" * 16000  # one second of 16 kHz PCM
        fast = speed_audio(raw, 2.0)
        slow = speed_audio(raw, 0.5)
        self.assertAlmostEqual(len(fast), len(raw) / 2, delta=len(raw) * 0.1)
        self.assertAlmostEqual(len(slow), len(raw) * 2, delta=len(raw) * 0.2)
        self.assertEqual(len(fast) % 2, 0)
        self.assertEqual(len(slow) % 2, 0)

    @unittest.skipUnless(supported() and shutil.which("ffmpeg"), "requires model Python and FFmpeg")
    def test_piper_stream_applies_configured_rate(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "voice.onnx").write_bytes(b"fixture")
            (base / "voice.onnx.json").write_text("{}")
            STATE["chunks"] = [FakeChunk(b"\x00\x40" * 16000)]
            with patch.dict(sys.modules, fake_piper_modules()):
                piper = Piper({"en": "voice.onnx"}, base, rate=2.0)
            audio = piper.speak("one second", "en")
        self.assertAlmostEqual(len(audio), 16000, delta=1600)

    def test_load_providers_wires_rate_and_rejects_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "rate.json"
            config.write_text('{"profile":"local","tts":{"provider":"flite","rate":1.25}}')
            providers = load_providers(config, False, ("tts",))
            self.assertEqual(providers.tts.rate, 1.25)
            config.write_text('{"profile":"local","tts":{"provider":"flite","rate":9}}')
            with self.assertRaisesRegex(ProviderError, "between 0.5 and 2.0"):
                load_providers(config, False, ("tts",))


if __name__ == "__main__":
    unittest.main()