import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from voxbridge import providers
from voxbridge.model_studio import compose, hex_preflight, inventory, preferences
from voxbridge.providers import (PARAKEET_FILES, WHISPER_FILES, PerLanguageASR, ProviderError, asr_problem, asr_sections,
                                 cuts_at_pause, load_providers, uses_asr)
from voxbridge.studio import mobile_profile_problem

PARAKEET = {"provider": "parakeet", "model": "../models/parakeet"}
WHISPER = {"model": "../models/whisper-base"}
BOTH = {"es": PARAKEET, "en": WHISPER}


class AsrSectionTests(unittest.TestCase):
    def test_single_and_per_language_shapes(self):
        self.assertEqual(asr_sections({"asr": WHISPER}), {None: WHISPER})
        self.assertEqual(asr_sections({"asr": BOTH}), BOTH)
        self.assertEqual(asr_sections({}), {})
        self.assertTrue(uses_asr({"asr": BOTH}, "parakeet"))
        self.assertTrue(uses_asr({"asr": BOTH}, "whisper"))
        self.assertFalse(uses_asr({"asr": BOTH}, "hex"))

    def test_the_pause_cut_follows_the_spoken_language(self):
        self.assertTrue(cuts_at_pause({"asr": BOTH}, "es"))
        self.assertFalse(cuts_at_pause({"asr": BOTH}, "en"))
        self.assertFalse(cuts_at_pause({"asr": BOTH}))


class AsrLoadingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "configs").mkdir()

    def profile(self, asr, **extra):
        path = self.root / "configs/p.json"
        path.write_text(json.dumps({"asr": asr, **extra}))
        return path

    def engines(self):
        return (patch.object(providers, "Parakeet", side_effect=lambda *a: Mock(**{"transcribe.return_value": "hola"})),
                patch.object(providers, "Whisper", side_effect=lambda *a: Mock(**{"transcribe.return_value": "hello"})))

    def test_each_language_reaches_its_own_recogniser(self):
        parakeet, whisper = self.engines()
        with parakeet, whisper:
            asr = load_providers(self.profile(BOTH), needs=("asr",)).asr
        self.assertIsInstance(asr, PerLanguageASR)
        self.assertEqual((asr.transcribe(b"", "es"), asr.transcribe(b"", "en")), ("hola", "hello"))
        with self.assertRaises(ProviderError):
            asr.transcribe(b"", "fr")

    def test_identical_sections_load_one_model(self):
        parakeet, whisper = self.engines()
        with parakeet, whisper as loader:
            load_providers(self.profile({"es": WHISPER, "en": dict(WHISPER)}), needs=("asr",))
        self.assertEqual(loader.call_count, 1)

    def test_a_single_section_is_loaded_as_before(self):
        parakeet, whisper = self.engines()
        with parakeet, whisper:
            asr = load_providers(self.profile(WHISPER), needs=("asr",)).asr
        self.assertNotIsInstance(asr, PerLanguageASR)

    def test_incomplete_or_mixed_shapes_fail(self):
        for bad in ({"es": PARAKEET}, {**BOTH, "model": "x"}, {"es": PARAKEET, "en": {}}, {"es": PARAKEET, "en": "x"}):
            with self.assertRaisesRegex(ProviderError, "asr.es"):
                load_providers(self.profile(bad), needs=("asr",))

    def test_model_studio_and_mobile_checks_read_both_sections(self):
        self.profile(BOTH)
        configs = {"p": "configs/p.json"}
        entry = inventory(self.root, configs)[0]
        self.assertEqual(entry["engine"], "ES: Parakeet v3 / EN: Faster Whisper · base")
        self.assertIn("Parakeet", entry["missing"])
        self.assertIn("Whisper", entry["missing"])
        for folder, files in (("parakeet", PARAKEET_FILES), ("whisper-base", WHISPER_FILES)):
            (self.root / "models" / folder).mkdir(parents=True)
            for name in files:
                (self.root / "models" / folder / name).write_bytes(b"x")
        with patch("voxbridge.model_studio.find_spec", return_value=object()):  # onnx-asr installed
            self.assertNotIn("Parakeet", inventory(self.root, configs)[0]["missing"])
        with patch("voxbridge.model_studio.find_spec", return_value=None):  # files alone are not enough
            self.assertIn("Parakeet", inventory(self.root, configs)[0]["missing"])
        self.assertIn("Whisper o Hex", mobile_profile_problem(self.root, configs, "p"))

    def test_the_model_folder_names_the_parakeet_weights(self):
        for folder, label in (("parakeet-v3", "Parakeet v3"), ("parakeet-ultra", "Parakeet Ultra")):
            self.profile({"provider": "parakeet", "model": "models/" + folder})
            self.assertEqual(inventory(self.root, {"p": "configs/p.json"})[0]["engine"], label)

    def test_hex_for_one_language_is_preflighted(self):
        cfg = {"asr": {"es": {"provider": "hex"}, "en": WHISPER}}
        with patch("voxbridge.hex_api.Hex") as hex_engine:
            hex_preflight(cfg, self.root)
        hex_engine.assert_called_once_with({"provider": "hex"}, self.root)

    def test_mobile_preflights_hex_beside_a_speech_server(self):
        self.profile({"es": {"provider": "hex"}, "en": {"provider": "hex"}}, s2st={"url": "x"})
        with patch("voxbridge.remote_s2s.is_external_s2s", return_value=False), \
             patch("voxbridge.remote_s2s.s2s_problem", return_value=""), \
             patch("voxbridge.studio.hex_preflight", side_effect=ValueError("Hex no responde")):
            self.assertEqual(mobile_profile_problem(self.root, {"p": "configs/p.json"}, "p"), "Hex no responde")


class StudioSelectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "configs").mkdir()
        common = {"profile": "local", "translation": {"es-en": {"model": "m"}}, "tts": {"provider": "piper"}}
        profiles = {"base": {"asr": WHISPER}, "parakeet": {"asr": PARAKEET}, "none": {}}
        for name, extra in profiles.items():
            (self.root / "configs" / (name + ".json")).write_text(json.dumps({**common, **extra}))
        self.configs = {name: "configs/" + name + ".json" for name in profiles}

    def compose(self, **picks):
        return compose(self.root, self.configs, {"config": "base", **picks})["asr"]

    def test_a_pick_applies_to_its_language_only(self):
        self.assertEqual(self.compose(asrEs="parakeet"), BOTH)
        self.assertEqual(self.compose(asrEs="", asrEn=""), WHISPER)
        self.assertEqual(self.compose(asrEs="parakeet", asrEn="parakeet"), PARAKEET)

    def test_unknown_or_recogniser_less_picks_fail(self):
        for pick in ("missing", "none"):
            with self.assertRaises(ValueError):
                self.compose(asrEn=pick)

    def test_picking_parakeet_adds_no_bundle_manifest(self):
        for name in ("base", "parakeet"):
            path = self.root / "configs" / (name + ".json")
            cfg = json.loads(path.read_text())
            if name == "parakeet":
                path.write_text(json.dumps({**cfg, "manifest": "m.json"}))
        composed = compose(self.root, self.configs, {"config": "base", "asrEs": "parakeet"})
        self.assertNotIn("manifest", composed)
        self.assertEqual(compose(self.root, self.configs, {"config": "parakeet"})["manifest"], "m.json")
        entry = next(m for m in inventory(self.root, self.configs) if m["id"] == "parakeet")
        self.assertIn("manifiesto", entry["missing"])
        self.assertEqual({k: v["manifest"] for k, v in entry["asr"].items()}, {"es": False, "en": False})

    def test_the_picks_are_saved_with_the_other_preferences(self):
        saved = {"call": "base", "callAsrEs": "parakeet"}
        preferences(self.root, self.configs, saved)
        self.assertEqual(preferences(self.root, self.configs), saved)
        with self.assertRaises(ValueError):
            preferences(self.root, self.configs, {"callAsrEn": "missing"})


class StudioRequirementTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_recogniser_problems_count_as_transcription_not_voice(self):
        source = (Path(__file__).parents[1] / "voxbridge/ui/app.js").read_text(encoding="utf-8")
        start = source.index("function missingFor(")
        function = source[start:source.index("\nfunction ", start + 1)]
        asr = ["Whisper", "Parakeet", asr_problem({"asr": {"es": PARAKEET}})]
        model = {"missing": [*asr, "en-es", "muestra de voz"]}
        script = function + ";const m=" + json.dumps(model) + \
            ';console.log(JSON.stringify(["engine","voice"].map(part=>missingFor(m,part))))'
        out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), [asr, ["muestra de voz"]])

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_only_the_recognisers_in_use_are_required(self):
        source = (Path(__file__).parents[1] / "voxbridge/ui/app.js").read_text(encoding="utf-8")
        functions = ""
        for name in ("missingFor", "recogniserMissing"):
            start = source.index("function " + name + "(")
            functions += source[start:source.index("\nfunction ", start + 1)] + "\n"
        ready, absent = {"missing": "", "manifest": False}, {"missing": "Parakeet", "manifest": False}
        models = [{"id": "base", "missing": ["Parakeet"], "asr": {"es": absent, "en": ready}},
                  {"id": "tiny", "missing": [], "asr": {"es": ready, "en": ready}}]
        chains = [{"config": "base"}, {"config": "base", "asrEs": "tiny"}, {"config": "base", "asrEn": "tiny"}]
        script = functions + "const info={models:" + json.dumps(models) + "};console.log(JSON.stringify(" \
            + json.dumps(chains) + ".map(recogniserMissing)))"
        out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), [["Parakeet"], [], ["Parakeet"]])


if __name__ == "__main__":
    unittest.main()
