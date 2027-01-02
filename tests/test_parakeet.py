import json
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from voxbridge.providers import ProviderError, Whisper, cuts_at_pause, load_providers

try:  # before any patch.dict(sys.modules): numpy cannot be imported twice
    import numpy
except ImportError:
    numpy = None


class WhisperRepetitionTests(unittest.TestCase):
    @unittest.skipUnless(numpy, "optional numpy not installed")
    def test_looping_text_is_not_returned(self):
        asr = object.__new__(Whisper)
        asr.model = Mock()
        asr.model.transcribe.return_value = (
            [SimpleNamespace(text=" Hola.", compression_ratio=1.1),
             SimpleNamespace(text=" de la" * 80, compression_ratio=12.0)], None)
        self.assertEqual(asr.transcribe(b"\0\0" * 320, "es"), "Hola.")


class CutAtPauseProfileTests(unittest.TestCase):
    def test_only_a_local_parakeet_recogniser_asks_for_it(self):
        parakeet = {"asr": {"provider": "parakeet", "model": "m"}}
        self.assertTrue(cuts_at_pause(parakeet))
        for other in ({}, {"asr": {"model": "m"}}, {"asr": {"provider": "hex"}}, {"asr": None},
                      {**parakeet, "profile": "hybrid", "cloud": {"asr": True}}):
            self.assertFalse(cuts_at_pause(other), other)


class ParakeetProfileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "model").mkdir()
        for name in ("config.json", "vocab.txt", "encoder-model.int8.onnx", "decoder_joint-model.int8.onnx"):
            (self.root / "model" / name).write_bytes(b"x")
        self.profile = self.root / "profile.json"
        self.profile.write_text(json.dumps({"asr": {"provider": "parakeet", "model": "model", "threads": 2}}))
        # The stand-in modules load no native code, so any Python version will do.
        python = patch("voxbridge.providers.require_model_python")
        python.start()
        self.addCleanup(python.stop)

    def modules(self, calls):
        class Model:
            def recognize(self, samples, sample_rate):
                calls.append((len(samples), sample_rate))
                return " hola "

        onnx_asr, runtime = ModuleType("onnx_asr"), ModuleType("onnxruntime")
        onnx_asr.load_model = lambda *args, **kwargs: calls.append((args, kwargs)) or Model()
        runtime.SessionOptions = type("SessionOptions", (), {})
        return patch.dict(sys.modules, {"onnx_asr": onnx_asr, "onnxruntime": runtime})

    @unittest.skipUnless(numpy, "optional numpy not installed")
    def test_profile_loads_a_local_model_and_transcribes(self):
        calls = []
        with self.modules(calls):
            providers = load_providers(self.profile, needs=("asr",))
            self.assertEqual(providers.asr.transcribe(b"\0\0" * 320, "es"), "hola")
        (name, path), options = calls[0]
        self.assertEqual((name, Path(path)), ("nemo-parakeet-tdt-0.6b-v3", (self.root / "model").resolve()))
        self.assertEqual(options["sess_options"].intra_op_num_threads, 2)
        self.assertEqual(calls[1], (320, 16000))

    def test_missing_package_and_missing_file(self):
        with patch.dict(sys.modules, {"onnx_asr": None}), self.assertRaisesRegex(ProviderError, "onnx-asr"):
            load_providers(self.profile, needs=("asr",))
        (self.root / "model" / "vocab.txt").unlink()
        with self.modules([]), self.assertRaises((ProviderError, ValueError, OSError)):
            load_providers(self.profile, needs=("asr",))


if __name__ == "__main__":
    unittest.main()
