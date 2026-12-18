import importlib.util
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from voxbridge.python_compat import supported, require_model_python

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("install_desktop", ROOT / "scripts/install_desktop.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallerTests(unittest.TestCase):
    def test_supported_versions(self):
        for version in ((3, 11), (3, 12)):
            self.assertTrue(supported(version, "cpython"))
        for version in ((3, 10), (3, 13), (3, 14), (4, 0)):
            self.assertFalse(supported(version, "cpython"))
        self.assertFalse(supported((3, 12), "pypy"))
        with patch("voxbridge.python_compat.supported", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "3.12"):
                require_model_python()

    def test_refuses_stale_venv_without_modification(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".venv"
            env.mkdir()
            marker = env / "keep.txt"
            marker.write_text("keep")
            with patch.object(installer.subprocess, "check_output", return_value="cpython 3 13\n"):
                with self.assertRaisesRegex(RuntimeError, "rename .venv"):
                    installer.prepare_environment(env, False)
            self.assertEqual(marker.read_text(), "keep")

    def test_fresh_venv_uses_current_python(self):
        if not supported():
            self.skipTest("requires supported Python")
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".venv"
            executable = installer.prepare_environment(env, False)
            result = subprocess.check_output([str(executable), "-c", "import sys; print(sys.version_info[:2])"],text=True)
            self.assertEqual(result.strip(), str(sys.version_info[:2]))
            self.assertEqual(installer.prepare_environment(env, False), executable)

    @unittest.skipUnless(shutil.which("sh"), "POSIX shell unavailable")
    def test_shell_wrappers(self):
        for name in ("install-linux.sh", "install-macos.sh"):
            script = ROOT / "scripts" / name
            subprocess.run(["sh", "-n", str(script)], check=True)
            output = subprocess.check_output(["sh", str(script), "--help"],text=True)
            self.assertIn("3.11/3.12", output)

    def test_real_unsupported_interpreter(self):
        newer = shutil.which("python3.13") or shutil.which("python3.14")
        if not newer:
            self.skipTest("newer CPython not installed")
        for script, flags in (("install_desktop.py", ["--models"]), ("check_model_stack.py", []),
                              ("install_models.py", ["--download"])):
            result = subprocess.run([newer, str(ROOT / "scripts" / script), *flags],capture_output=True,text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("3.12", result.stderr)


if __name__ == "__main__":
    unittest.main()
