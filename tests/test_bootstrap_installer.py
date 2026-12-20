"""One-line installer: OS routing, argument forwarding and safe updates (no network)."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/install.sh"


@unittest.skipUnless(os.name == "posix" and shutil.which("sh") and shutil.which("git"), "POSIX sh and git required")
class BootstrapInstallerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source, self.target, self.bin = self.root / "source", self.root / "my install", self.root / "bin"
        (self.source / "scripts").mkdir(parents=True)
        self.bin.mkdir()
        for platform in ("linux", "macos"):
            (self.source / "scripts" / f"install-{platform}.sh").write_text(
                f'echo {platform}; for a in "$@"; do echo "arg=$a"; done\n')
        self.git("init", "-q", "-b", "main")
        self.commit("first")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.source), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)

    def install(self, *args, system="Linux"):
        for name, output in (("uname", system), ("id", "1000")):
            fake = self.bin / name
            fake.write_text(f"#!/bin/sh\necho {output}\n")
            fake.chmod(0o700)
        env = {**os.environ, "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
               "VOXBRIDGE_REPO": self.source.as_uri(), "VOXBRIDGE_DIR": str(self.target), "VOXBRIDGE_REF": "main"}
        # Feed the script through stdin, as `curl ... | sh -s --` does.
        return subprocess.run(["sh", "-s", "--", *args], input=SCRIPT.read_text(), env=env,
                              capture_output=True, text=True)

    def test_routes_by_system_and_forwards_arguments(self):
        for system, platform in (("Linux", "linux"), ("Darwin", "macos")):
            with self.subTest(system=system):
                result = self.install("--models", "--ref", "main", "two words", system=system)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines()[1:], [platform, "arg=--models", "arg=two words"])

    def test_windows_shell_and_unknown_system_stop_before_fetching(self):
        for system in ("MINGW64_NT-10.0", "FreeBSD"):
            with self.subTest(system=system):
                self.assertNotEqual(self.install(system=system).returncode, 0)
                self.assertFalse(self.target.exists())

    def test_rerun_updates_but_keeps_local_changes(self):
        self.assertEqual(self.install().returncode, 0)
        (self.source / "new.txt").write_text("v2")
        self.commit("second")
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual((self.target / "new.txt").read_text(), "v2")
        (self.target / "new.txt").write_text("mine")
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("local changes", result.stderr)
        self.assertEqual((self.target / "new.txt").read_text(), "mine")

    def test_refuses_unrelated_directory(self):
        self.target.mkdir()
        (self.target / "keep.txt").write_text("keep")
        self.assertNotEqual(self.install().returncode, 0)
        self.assertEqual([p.name for p in self.target.iterdir()], ["keep.txt"])


if __name__ == "__main__":
    unittest.main()
