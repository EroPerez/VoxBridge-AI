import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from voxbridge.model_studio import preferences, inventory, hex_catalog
from voxbridge.providers import decoding_beams
from voxbridge.studio import CONFIGS, ROOT


class ModelStudioTest(unittest.TestCase):
    def test_settings_are_scoped_and_consent_cannot_be_saved(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            settings = dict(theme="system", call="installed.example", listen="hex.example",
                            filePreset="quality", listenPreset="fast")
            preferences(root, CONFIGS, settings)
            for request in [{"cloud": True}, {"call": "../config"}, {"record": "true"},
                            {"filePreset": "unsafe"}, {"theme": "other"}]:
                with self.assertRaises(ValueError):
                    preferences(root, CONFIGS, request)
            self.assertEqual(preferences(root, CONFIGS), settings)

    def test_catalog(self):
        models = {item["id"]: item for item in inventory(ROOT, CONFIGS)}
        self.assertNotIn("flite-en", models)
        self.assertTrue(models["hex.example"]["hex"])
        self.assertTrue(models["cloud.example"]["hybrid"])
        self.assertEqual(models["installed.example"]["voice"], "piper")

    def test_hex_only_reports_display_fields(self):
        with patch("voxbridge.hex_api.Hex") as client:
            client.return_value.request.return_value = {"models": [
                {"name": "Parakeet", "installed": True, "token": "private"}]}
            self.assertEqual(hex_catalog(), [{"name": "Parakeet", "installed": True}])

    def test_local_beam_sizes(self):
        for preset, expected in [("fast", (1, 1)), ("balanced", (1, 2)), ("quality", (4, 4))]:
            with patch.dict(os.environ, VOXBRIDGE_PRESET=preset):
                self.assertEqual(decoding_beams(), expected)
