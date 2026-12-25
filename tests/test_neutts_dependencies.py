import json
from pathlib import Path
import queue
import tempfile
import unittest
from unittest.mock import patch

from scripts import install_clone
from voxbridge.live import worker
from voxbridge.model_studio import clone_status, inventory, practice_voices
from voxbridge.pipeline import Route
from voxbridge.providers import NEUTTS_FILES, VoiceClone, ProviderError, missing_xtts_packages


class CloneDependenciesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cfg = self.root / "clone.json"
        self.voice = dict(provider="neutts", model=".", reference_transcript="Hola, esta es mi voz.",
                          consent="own_or_authorized_voice", reference_wav="sample.wav")
        (self.root / "sample.wav").touch()
        self.cfg.write_text(json.dumps(dict(asr=dict(provider="hex"), tts=self.voice)))
        for name in NEUTTS_FILES:
            (self.root / name).write_bytes(b"weights")
        self.configs = {"clone": self.cfg.name}

    @patch("importlib.util.find_spec", side_effect=lambda name: None if name == "soundfile" else object())
    def test_partial_install_with_complete_voice_files(self, find):
        status = clone_status(self.root)
        self.assertFalse(status["engine"])
        self.assertEqual(status["missing_packages"], ["soundfile"])
        model = inventory(self.root, self.configs)[0]
        self.assertEqual(model["missing"], ["soundfile"])
        self.assertEqual(model["missing_packages"], ["soundfile"])
        self.assertEqual(practice_voices(self.root, self.configs, "linux")[0]["missing"], ["soundfile"])
        with self.assertRaisesRegex(RuntimeError, "soundfile"):
            install_clone.verify()
        with patch("voxbridge.hex_api.Hex"):
            results = queue.Queue()
            worker(self.cfg, False, [Route("es", "es", "normalize")]*2, queue.Queue(), results)
        error, kind, message = results.get_nowait()
        self.assertEqual((error, kind), ("error", "ProviderError"))
        self.assertIn("soundfile", message)
        self.assertIn("Clonación", message)
        find.side_effect = None
        self.assertEqual(missing_xtts_packages(), [])

    @patch("voxbridge.providers.missing_neutts_packages", return_value=[])
    def test_import_error_does_not_disclose_path(self, _):
        with patch.object(VoiceClone, "_load", side_effect=ImportError("/home/private/secret", name="soundfile")):
            with self.assertRaisesRegex(ProviderError, "soundfile") as error:
                VoiceClone(self.voice, self.root)
        self.assertNotIn("private", str(error.exception))

    @patch("voxbridge.providers.missing_neutts_packages", return_value=[])
    def test_missing_transcript_fails_closed(self, _):
        voice = dict(self.voice)
        voice.pop("reference_transcript")
        with self.assertRaisesRegex(ProviderError, "transcripción"):
            VoiceClone(voice, self.root)

    def test_voice_not_required_for_captions(self):
        requests, results = queue.Queue(), queue.Queue()
        requests.put(None)
        with patch("voxbridge.hex_api.Hex"), patch("voxbridge.providers.missing_xtts_packages") as probe:
            worker(self.cfg, False, [Route("en", "en", "captions")]*2, requests, results)
            probe.assert_not_called()
        msg = results.get_nowait()
        self.assertEqual(msg[:3], ("ready", False, False))
        # Caption-only routes load neither translator nor TTS.
        self.assertEqual(msg[3], {"asr": "local", "translator": "none", "tts": "none", "tts_streaming": False})


if __name__ == "__main__":
    unittest.main()