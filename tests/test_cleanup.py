import json
import tempfile
import unittest
from pathlib import Path

from voxbridge.cleanup import DEFAULT_FILLERS, Fillers, load_fillers
from voxbridge.pipeline import Route, process, process_stream
from voxbridge.providers import load_providers


class FillersStripTest(unittest.TestCase):
    def setUp(self):
        self.fillers = Fillers(DEFAULT_FILLERS)

    def test_removes_default_fillers_and_tidies(self):
        self.assertEqual(self.fillers.strip("Um, hola mundo.", "en"), "hola mundo.")
        self.assertEqual(self.fillers.strip("Eh, ¿cómo estás?", "es"), "¿cómo estás?")
        self.assertEqual(self.fillers.strip("hola um , mundo", "en"), "hola, mundo")
        self.assertEqual(self.fillers.strip("Hello, uh world", "en"), "Hello, world")

    def test_word_boundaries_protect_real_words(self):
        # Fillers only match as whole words; lookalikes stay untouched.
        for text in ("The umbrella is here", "super humph", "I am under the umbrella",
                     "Well, okay then"):
            self.assertEqual(self.fillers.strip(text, "en"), text)

    def test_all_filler_utterance_becomes_empty(self):
        self.assertEqual(self.fillers.strip("Um.", "en"), "")
        self.assertEqual(self.fillers.strip("eh", "es"), "")

    def test_other_language_passes_through(self):
        # An es utterance is not cleaned with en patterns and vice versa.
        self.assertEqual(self.fillers.strip("Eh, hola", "es"), "hola")
        self.assertEqual(self.fillers.strip("Um, hola", "es"), "Um, hola")

    def test_custom_multiword_entries(self):
        custom = Fillers({"en": ["you know", "sort of"], "es": []})
        self.assertEqual(custom.strip("It is, you know, fine", "en"), "It is, fine")
        self.assertEqual(custom.strip("Eh, hola", "es"), "Eh, hola")

    def test_validation_bounds(self):
        with self.assertRaises(ValueError):
            Fillers({})
        with self.assertRaises(ValueError):
            Fillers({"fr": ["bon"]})
        with self.assertRaises(ValueError):
            Fillers({"en": "um"})
        with self.assertRaises(ValueError):
            Fillers({"en": ["x" * 41]})
        with self.assertRaises(ValueError):
            Fillers({"en": ["um\x00"]})
        with self.assertRaises(ValueError):
            Fillers({"en": [], "es": []})
        with self.assertRaises(ValueError):
            Fillers({"en": list(range(101))})
        with self.assertRaises(ValueError):
            self.fillers.strip(42, "en")


class LoadFillersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_and_custom_file(self):
        self.assertIsInstance(load_fillers(True, self.base), Fillers)
        path = self.base / "fillers.json"
        path.write_text(json.dumps({"en": ["um", "um"]}), encoding="utf-8")
        custom = load_fillers(str(path), self.base)
        self.assertEqual(custom.strip("Um um here", "en"), "here")
        with self.assertRaises(ValueError):
            load_fillers("missing.json", self.base)
        with self.assertRaises(ValueError):
            load_fillers(False, self.base)
        with self.assertRaises(ValueError):
            load_fillers(5, self.base)
        broken = self.base / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        with self.assertRaises(ValueError):
            load_fillers(str(broken), self.base)
        oversized = self.base / "big.json"
        oversized.write_text(" " * (65 * 1024), encoding="utf-8")
        with self.assertRaises(ValueError):
            load_fillers(str(oversized), self.base)


class FakeASR:
    def __init__(self, text):
        self.text = text

    def transcribe(self, pcm, language):
        return self.text


class FakeTranslator:
    def translate(self, text, source, target):
        return "Um, hello world."


class FakeTTS:
    def speak(self, text, language):
        return b"\x00\x00"


class FakeS2S:
    def translate_speech(self, pcm, target, source):
        return "", "server text", b"\x00\x00"

    def translate_text(self, pcm, target, source):
        return "", "server text"


class FakeProviders:
    def __init__(self, asr_text, fillers, s2s=None):
        self.asr = FakeASR(asr_text)
        self.translator = FakeTranslator()
        self.tts = FakeTTS()
        self.s2s = s2s
        self.fillers = fillers


class PipelineCleanupTest(unittest.TestCase):
    def setUp(self):
        self.fillers = Fillers(DEFAULT_FILLERS)

    def test_process_cleans_before_translation(self):
        # The original is cleaned in the source language (es); the fake
        # translation carries an en filler that must be cleaned too.
        providers = FakeProviders("Eh, hola mundo.", self.fillers)
        original, translated, audio = process(providers, b"", Route("es", "en", "translate"))
        self.assertEqual(original, "hola mundo.")
        self.assertEqual(translated, "hello world.")
        self.assertEqual(audio, b"\x00\x00")

    def test_process_without_fillers_stays_verbatim(self):
        providers = FakeProviders("Eh, hola mundo.", None)
        original, translated, _ = process(providers, b"", Route("es", "en", "translate"))
        self.assertEqual(original, "Eh, hola mundo.")
        self.assertEqual(translated, "Um, hello world.")

    def test_process_stream_cleans(self):
        providers = FakeProviders("Eh, hola mundo.", self.fillers)
        results = list(process_stream(providers, b"", Route("es", "en", "captions")))
        self.assertEqual([(original, translated) for original, translated, _ in results],
                         [("hola mundo.", "hello world.")])

    def test_all_filler_phrase_is_dropped(self):
        providers = FakeProviders("Eh.", self.fillers)
        self.assertEqual(process(providers, b"", Route("es", "en", "translate")), ("", "", b""))

    def test_speech_server_captions_only(self):
        providers = FakeProviders("Eh, server caption.", self.fillers, s2s=FakeS2S())
        original, translated, audio = process(providers, b"", Route("es", "en", "translate"))
        self.assertEqual(original, "server caption.")
        self.assertEqual(translated, "server text")
        self.assertEqual(audio, b"\x00\x00")


class ProviderConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def load(self, cfg):
        path = self.base / "profile.json"
        path.write_text(json.dumps(cfg), encoding="utf-8")
        return load_providers(str(path), needs=())

    def test_fillers_flag_and_path(self):
        self.assertIsNone(self.load({}).fillers)
        self.assertIsNone(self.load({"fillers": False}).fillers)
        self.assertIsInstance(self.load({"fillers": True}).fillers, Fillers)
        (self.base / "fillers.json").write_text(json.dumps({"es": ["eh"]}), encoding="utf-8")
        self.assertIsInstance(self.load({"fillers": "fillers.json"}).fillers, Fillers)
        with self.assertRaises(ValueError):
            self.load({"fillers": "missing.json"})


if __name__ == "__main__":
    unittest.main()
