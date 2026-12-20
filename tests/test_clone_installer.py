"""Clone installation owns the complete stack and refuses global Python."""
import re
import importlib.util
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from voxbridge.model_studio import clone_status

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("install_clone", ROOT / "scripts/install_clone.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class CloneInstallerTests(unittest.TestCase):
    def test_requirements_declare_audio_stack(self):
        requirements = (ROOT / "requirements-clone.txt").read_text()
        for package in ("torch", "torchaudio", "torchcodec", "coqui-tts"):
            self.assertTrue(any(line.startswith(package + ">=")
                                for line in requirements.splitlines()), package)

    def test_lock_pins_audio_stack_with_hashes(self):
        lock = (ROOT / "locks/clone.txt").read_text()
        for package in ("torch", "torchaudio", "torchcodec", "coqui-tts"):
            self.assertTrue(any(line.startswith(package + "==")
                                for line in lock.splitlines()), package)
        self.assertIn("--hash=sha256:", lock)

    def test_locks_agree_on_shared_packages(self):
        # Installers pass several locks to one pip command; differing pins cannot resolve.
        spec = importlib.util.spec_from_file_location("update_locks", ROOT / "scripts/update_locks.py")
        update_locks = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(update_locks)
        locks = {path.name: path.read_text() for path in sorted((ROOT / "locks").glob("*.txt"))}
        for triple, marker, _ in update_locks.TARGETS:
            pins = {}
            for name, text in locks.items():
                if f"# NOTE: {triple} could not be resolved" in text:
                    continue  # that feature cannot be installed on this target at all
                for line in text.splitlines():
                    entry = re.match(r"([A-Za-z0-9_.-]+)==([^ ;\\]+)", line)
                    if entry and (";" not in line or marker in line):
                        other = pins.setdefault(entry[1].lower(), (entry[2], name))
                        self.assertEqual(entry[2], other[0], f"{entry[1]}: {name} vs {other[1]} on {triple}")

    def test_global_python_rejected_before_pip(self):
        with patch.object(installer.sys, "prefix", installer.sys.base_prefix), \
                patch.object(installer.subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, ".venv"):
                installer.main([])
            run.assert_not_called()

    @patch("voxbridge.providers.missing_xtts_packages", return_value=[])
    def test_install_and_verify_use_same_interpreter(self, _packages):
        with patch.object(installer, "check_environment"), \
                patch.object(installer.subprocess, "run") as run:
            self.assertEqual(installer.main([]), 0)
        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual(len(commands), 3)
        self.assertTrue(all(cmd[0] == installer.sys.executable for cmd in commands))
        self.assertEqual(commands[0][1:6], ["-m", "pip", "install", "--require-hashes", "-r"])
        self.assertEqual(commands[0][-1], str(ROOT / "locks/clone.txt"))
        self.assertEqual(commands[1][1:], ["-m", "pip", "check"])
        self.assertIn("TTS.tts.models.xtts", commands[2][-1])

    @patch("voxbridge.providers.missing_xtts_packages", return_value=[])
    def test_check_does_not_install(self, _packages):
        with patch.object(installer, "check_environment"), \
                patch.object(installer.subprocess, "run") as run:
            installer.main(["--check"])
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[0][1], "-c")

    @patch("voxbridge.providers.missing_xtts_packages", return_value=[])
    def test_failed_import_is_not_success(self, _packages):
        with patch.object(installer, "check_environment"), \
                patch.object(installer.subprocess, "run",
                             side_effect=subprocess.CalledProcessError(1, ["python"])):
            with self.assertRaisesRegex(RuntimeError, "la importación falló"):
                installer.main(["--check"])

    def test_partial_engine_is_not_installed(self):
        for missing in ("TTS", "torch", "torchaudio", "torchcodec"):
            with self.subTest(missing=missing), \
                    patch("importlib.util.find_spec",
                          side_effect=lambda name: None if name == missing else object()):
                self.assertFalse(clone_status(ROOT)["engine"])

    def test_complete_engine_is_detected(self):
        with patch("importlib.util.find_spec", return_value=object()):
            self.assertTrue(clone_status(ROOT)["engine"])


if __name__ == "__main__":
    unittest.main()
