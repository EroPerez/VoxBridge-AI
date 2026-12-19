import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from voxbridge import path_picker


class PathPickerTests(unittest.TestCase):
    def result(self, kind, output, external=True, code=0):
        response = subprocess.CompletedProcess([], code, output.encode())
        with patch.object(path_picker, "_dialog", return_value=(["picker"], external)), \
             patch.object(subprocess, "run", return_value=response):
            return path_picker.pick_path(kind)

    def test_native_results_and_type_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "Mi sesión"
            directory.mkdir()
            audio = directory / "Reunión 1.wav"
            audio.touch()
            self.assertEqual(self.result("audio", str(audio)+"\n"), str(audio))
            self.assertEqual(self.result("directory", json.dumps(str(directory)), False), str(directory))
            for kind, selection in [("directory", audio), ("audio", directory),
                                    ("audio", "relative.wav"), ("directory", directory / "missing"),
                                    ("audio", str(audio)+"\nsecond.wav")]:
                with self.assertRaises(ValueError):
                    self.result(kind, str(selection))

    def test_cancel_and_invalid_request(self):
        with patch.object(path_picker.sys, "platform", "linux"):
            self.assertIsNone(self.result("audio", "", code=1))
        self.assertIsNone(self.result("directory", "null", False))
        self.assertIsNone(self.result("audio", "\n"))
        with patch.object(subprocess, "run") as run:
            for kind in ("file --output", [], None, "save"):
                with self.assertRaises(ValueError):
                    path_picker.pick_path(kind)
            run.assert_not_called()

    def test_platform_dialogs(self):
        with patch.object(path_picker.sys, "platform", "linux"), \
             patch.object(path_picker.shutil, "which", side_effect=lambda name: name):
            self.assertIn("--directory", path_picker._dialog("directory")[0])
            self.assertNotIn("--directory", path_picker._dialog("audio")[0])
        with patch.object(path_picker.sys, "platform", "darwin"):
            self.assertIn("choose folder", path_picker._dialog("directory")[0][-1])
            self.assertIn("choose file", path_picker._dialog("audio")[0][-1])
        with patch.object(path_picker.sys, "platform", "win32"):
            cmd, external = path_picker._dialog("audio")
            self.assertFalse(external)
            self.assertIn("voxbridge.path_picker", cmd)

    def test_timeout_and_unavailable_dialog(self):
        for error in (OSError(), subprocess.TimeoutExpired(["picker"], 300)):
            with patch.object(subprocess, "run", side_effect=error):
                with self.assertRaises(ValueError):
                    path_picker.pick_path("directory")
