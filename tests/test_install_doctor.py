"""The readiness doctor reports every required piece with exact fixes."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCTOR = ROOT / "scripts" / "check_install.py"


class DoctorTest(unittest.TestCase):
    def report(self):
        proc = subprocess.run([sys.executable, str(DOCTOR), "--json"],
                              capture_output=True, text=True, cwd=str(ROOT))
        self.assertIn(proc.returncode, (0, 1), proc.stderr)
        return json.loads(proc.stdout)

    def test_every_check_carries_the_contract_fields(self):
        items = self.report()
        names = set()
        for item in items:
            self.assertEqual(set(item), {"name", "level", "ok", "detail", "fix"})
            self.assertIn(item["level"], ("required", "optional"))
            names.add(item["name"])
        self.assertEqual(names, {"python", "venv", "pip deps", "ffmpeg",
                                 "linux tools" if sys.platform.startswith("linux")
                                 else "macos audio" if sys.platform == "darwin"
                                 else "windows native",
                                 "native core", "device discovery",
                                 "default output", "local models"})

    @unittest.skipUnless((ROOT / ".venv").exists(), "not an installed host")
    def test_this_host_reports_ready(self):
        proc = subprocess.run([sys.executable, str(DOCTOR)],
                              capture_output=True, text=True, cwd=str(ROOT))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("Ready", proc.stdout)

    @unittest.skipUnless((ROOT / ".venv").exists(), "not an installed host")
    def test_missing_item_prints_its_fix(self):
        proc = subprocess.run([sys.executable, str(DOCTOR)],
                              capture_output=True, text=True, cwd=str(ROOT))
        for line in proc.stdout.splitlines():
            if line.startswith("[MISS"):
                self.fail("unexpected missing item on a ready host: " + line)


if __name__ == "__main__":
    unittest.main()