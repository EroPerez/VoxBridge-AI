import json
import tempfile
import unittest
from pathlib import Path

from voxbridge.glossary import Glossary, load_glossaries
from voxbridge.providers import Marian, ProviderError


class FakeResult:
    def __init__(self, text):
        self.hypotheses = [text]


class FakeModel:
    def __init__(self, output):
        self.output = output
        self.batches = []

    def translate_batch(self, batch, **kwargs):
        self.batches.append(batch)
        return [FakeResult(self.output)]


class FakeTokenizer:
    def encode(self, text, out_type=str):
        return text.split()

    def convert_ids_to_tokens(self, ids):
        return ids

    def convert_tokens_to_ids(self, hypothesis):
        return hypothesis.split()

    def decode(self, ids, skip_special_tokens=True):
        return " ".join(ids)


def marian(output, glossaries=None):
    instance = object.__new__(Marian)
    instance.models = {"en-es": (FakeModel(output), FakeTokenizer(), None)}
    instance.glossaries = glossaries or {}
    return instance


class GlossaryTest(unittest.TestCase):
    def test_validation(self):
        for mapping in ({}, "nope", {"a": 5}, {"a": ""}, {"": "b"},
                        {"a": "GLTERM0"}, {"x" * 121: "b"}, {"a": "b\x00c"}):
            with self.assertRaises(ValueError):
                Glossary(mapping)
        self.assertEqual(len(Glossary({f"term{i}": f"valor{i}" for i in range(500)}).entries), 500)
        with self.assertRaises(ValueError):
            Glossary({f"term{i}": f"valor{i}" for i in range(501)})

    def test_masking_prefers_longest_and_word_boundaries(self):
        glossary = Glossary({"new york": "Nueva York", "new": "nuevo", "go": "ir"})
        masked, targets = glossary.apply("New York is new, and going strong; go home.")
        self.assertEqual(masked, "GLTERM0 is GLTERM1, and going strong; GLTERM2 home.")
        self.assertEqual(targets, ["Nueva York", "nuevo", "ir"])

    def test_no_match_and_reserved_input(self):
        glossary = Glossary({"machine learning": "aprendizaje automático"})
        self.assertEqual(glossary.apply("plain text"), ("plain text", None))
        with self.assertRaises(ValueError):
            glossary.apply("already GLTERM0 here")
        with self.assertRaises(ValueError):
            glossary.apply("   ")

    def test_restore_failures(self):
        glossary = Glossary({"term": "valor"})
        self.assertEqual(glossary.restore("a GLTERM0 b", ["valor"]), "a valor b")
        self.assertEqual(glossary.restore("a glterm 0 b", ["valor"]), "a valor b")
        with self.assertRaises(ValueError):
            glossary.restore("a GLTERM3 b", ["valor"])
        with self.assertRaises(ValueError):
            glossary.restore("text", None)
        with self.assertRaises(ValueError):
            glossary.restore(42, ["valor"])

    def test_load_glossaries(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "glossary.json").write_text(json.dumps(
                {"en-es": {"term": "valor"}, "es-en": {"valor": "term"}}))
            loaded = load_glossaries("glossary.json", base)
            self.assertEqual(set(loaded), {"en-es", "es-en"})
            self.assertEqual(loaded["en-es"].entries, [("term", "valor")])
            (base / "bad.json").write_text(json.dumps({"fr-es": {}}))
            with self.assertRaisesRegex(ValueError, "Unsupported glossary direction"):
                load_glossaries("bad.json", base)
            (base / "list.json").write_text("[]")
            with self.assertRaises(ValueError):
                load_glossaries("list.json", base)
            (base / "huge.json").write_text(" " * (64 * 1024 + 1))
            with self.assertRaisesRegex(ValueError, "oversized"):
                load_glossaries("huge.json", base)
            with self.assertRaisesRegex(ValueError, "missing or oversized"):
                load_glossaries("absent.json", base)


class MarianGlossaryTest(unittest.TestCase):
    def test_glossary_terms_are_restored_after_translation(self):
        instance = marian("i use glterm0 daily.",
                          {"en-es": Glossary({"machine learning": "aprendizaje automático"})})
        self.assertEqual(instance.translate("I use machine learning daily.", "en", "es"),
                         "i use aprendizaje automático daily.")

    def test_without_glossary_translation_is_unchanged(self):
        instance = marian("hola mundo")
        self.assertEqual(instance.translate("hello world", "en", "es"), "hola mundo")

    def test_invented_placeholder_fails_closed(self):
        instance = marian("i use GLTERM9 daily.",
                          {"en-es": Glossary({"machine learning": "aprendizaje automático"})})
        with self.assertRaisesRegex(ProviderError, "Glossary term lost"):
            instance.translate("I use machine learning daily.", "en", "es")

    def test_same_language_short_circuits(self):
        instance = marian("should not run")
        self.assertEqual(instance.translate("plain text", "en", "en"), "plain text")


if __name__ == "__main__":
    unittest.main()