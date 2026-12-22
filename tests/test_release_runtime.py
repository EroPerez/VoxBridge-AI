import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from voxbridge import runtime
from voxbridge.studio import build_command
from scripts.build_executable import clone_flags, freeze_exclusions
from scripts.package_desktop import version_ok


class ReleaseRuntimeTests(unittest.TestCase):
    def test_source_command_and_allowlist(self):
        self.assertIn("-m", runtime.command("voxbridge", "process"))
        self.assertEqual(runtime.command("voxbridge.clone_download")[1:3],
                         ["-m", "voxbridge.clone_download"])
        self.assertTrue(Path(runtime.command("adapters.linux.bridge", "devices")[1]).as_posix().endswith("adapters/linux/bridge.py"))
        with self.assertRaises(ValueError):
            runtime.command("os")

    def test_frozen_child_dispatch(self):
        with patch.object(runtime.sys, "frozen", True, create=True):
            cmd = runtime.command("voxbridge.speech_preview", "config.json", "en")
            self.assertEqual(cmd, [runtime.sys.executable, "--vb-run", "voxbridge.speech_preview", "config.json", "en"])
            route = build_command("hex", {"input": "test.wav"})
            self.assertEqual(route[:4], [runtime.sys.executable, "--vb-run", "voxbridge", "hex-import"])

    def test_phoneme_creation_child_is_allowed(self):
        args = ("--destination", "models/phoneme", "--consent")
        command = runtime.command("scripts.create_phoneme_model", *args)
        self.assertEqual(command[0], runtime.sys.executable)
        self.assertTrue(Path(command[1]).as_posix().endswith("scripts/create_phoneme_model.py"))
        self.assertEqual(command[2:], list(args))
        with patch.object(runtime.sys, "frozen", True, create=True):
            self.assertEqual(runtime.command("scripts.create_phoneme_model", *args),
                             [runtime.sys.executable, "--vb-run", "scripts.create_phoneme_model", *args])

    def test_writable_data_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            resources = root / "resources"
            (resources / "configs").mkdir(parents=True)
            template = resources / "configs/example.json"
            template.write_text("default", encoding="utf-8")
            data = root / "user-data"
            with patch.object(runtime.sys, "frozen", True, create=True), patch.object(runtime.sys, "_MEIPASS", str(resources), create=True), patch.dict(os.environ, {"VOXBRIDGE_DATA_DIR": str(data)}):
                self.assertEqual(runtime.initialize_data(), data.resolve())
                user = data / "configs/example.json"
                self.assertEqual(user.read_text(), "default")
                user.write_text("custom", encoding="utf-8")
                template.write_text("new version", encoding="utf-8")
                runtime.initialize_data()
                self.assertEqual(user.read_text(), "custom")

    def test_linux_external_loader_paths(self):
        with patch.object(runtime.sys, "frozen", True, create=True), patch.object(runtime.sys, "platform", "linux"), patch.dict(os.environ, {"LD_LIBRARY_PATH": "/bundle", "LD_LIBRARY_PATH_ORIG": "/system"}):
            self.assertEqual(runtime.external_env()["LD_LIBRARY_PATH"], "/system")
            self.assertEqual(os.environ["LD_LIBRARY_PATH"], "/bundle")

    def test_initialize_data_creates_the_model_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            resources = Path(tmp) / "resources"
            (resources / "configs").mkdir(parents=True)
            with patch.object(runtime.sys, "frozen", True, create=True), \
                    patch.object(runtime.sys, "_MEIPASS", str(resources), create=True), \
                    patch.dict(os.environ, {"VOXBRIDGE_DATA_DIR": str(data)}):
                runtime.initialize_data()
            self.assertTrue((data / "models").is_dir())
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(runtime, "SOURCE_ROOT", Path(tmp)), \
                    patch.object(runtime, "frozen", return_value=False):
                runtime.initialize_data()
            self.assertTrue((Path(tmp) / "models").is_dir())

    def test_clone_variant_flags_bundle_torch_and_narrow_the_exclusions(self):
        self.assertEqual(freeze_exclusions(False), ["TTS", "torch", "tensorflow", "transformers"])
        self.assertEqual(freeze_exclusions(True), ["tensorflow"])
        flags = clone_flags(True)
        self.assertEqual(clone_flags(False), [])
        # The rc.9 clone bundle shipped partial directories for Coqui's
        # transitive dependencies (namespace packages at runtime); the whole
        # runtime closure must be collected explicitly.
        for package in ("torch", "torchaudio", "torchcodec", "TTS", "numpy", "packaging",
                        "typing-extensions", "transformers", "certifi", "regex", "soundfile",
                        "monotonic-alignment-search", "coqui-tts-trainer", "torchgen"):
            self.assertIn(package, flags)
        self.assertIn("--collect-all", flags)
        self.assertIn("coqui-tts", flags)

    def test_clone_stack_check_is_dispatchable(self):
        self.assertIn("scripts.check_clone_stack", runtime.MODULES)
        self.assertTrue(Path(runtime.command("scripts.check_clone_stack")[1]).as_posix().endswith("scripts/check_clone_stack.py"))
        with patch.object(runtime.sys, "frozen", True, create=True):
            self.assertEqual(runtime.command("scripts.check_clone_stack"),
                             [runtime.sys.executable, "--vb-run", "scripts.check_clone_stack"])

    def test_version_validation(self):
        for version in ("0.3.0", "1.0.0-rc.2"):
            self.assertTrue(version_ok(version))
        for version in ("../escape", "v1.0.0", "1.2", "1.0.0;echo"):
            self.assertFalse(version_ok(version))


if __name__ == "__main__":
    unittest.main()
