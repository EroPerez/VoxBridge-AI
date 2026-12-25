import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("package_desktop", ROOT / "scripts/package_desktop.py")
package_desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package_desktop)


def fake_bundle(root):
    bundle = root / "VoxBridge"
    (bundle / "_internal").mkdir(parents=True)
    (bundle / "VoxBridge").write_text("#!/bin/sh\n")
    (bundle / "VoxBridge").chmod(0o755)
    (bundle / "_internal/data.txt").write_text("x")
    return bundle


class PackageDesktopTests(unittest.TestCase):
    def test_asset_suffix_validation_allows_empty_and_rejects_bare_words(self):
        cases = ([], False), (["--asset-suffix", "clone"], True), (["--asset-suffix=-clone"], False)
        for extra, bad in cases:
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as directory:
                # A missing bundle: a real dist/VoxBridge must never get packaged by a test.
                proc = subprocess.run([sys.executable, str(ROOT / "scripts/package_desktop.py"),
                                       "--version", "0.3.0", "--bundle", str(Path(directory) / "none"),
                                       "--output", str(Path(directory) / "out"), *extra],
                                      capture_output=True, text=True)
                self.assertEqual("Asset suffix must look like -clone" in proc.stderr, bad)

    def test_asset_names_follow_hex_scheme(self):
        self.assertEqual(package_desktop.asset_base("0.3.0", "linux", "arm64"), "voxbridge-0.3.0-linux-arm64")
        self.assertEqual(package_desktop.asset_base("0.3.0-rc.1", "macos", "x64"), "voxbridge-0.3.0-rc.1-macos-x64")

    def test_rpm_version_orders_prereleases_before_final(self):
        self.assertEqual(package_desktop.rpm_version("0.3.0"), ("0.3.0", "1"))
        self.assertEqual(package_desktop.rpm_version("0.3.0-rc.1"), ("0.3.0", "0.rc.1"))
        self.assertNotIn("-", package_desktop.rpm_version("1.2.3-beta-2")[1])

    def test_spec_declares_architecture_and_paths(self):
        text = package_desktop.rpm_spec("0.3.0", "arm64", "/tmp/stage")
        self.assertIn("BuildArch: aarch64", text)
        self.assertIn("cp -a /tmp/stage/.", text)
        for path in ("/opt/voxbridge", "/usr/bin/voxbridge", "/usr/share/applications/voxbridge.desktop"):
            self.assertIn(path, text)

    def test_version_validation(self):
        self.assertTrue(package_desktop.version_ok("0.3.0-rc.1"))
        self.assertFalse(package_desktop.version_ok("v0.3.0"))

    @unittest.skipUnless(shutil.which("dpkg-deb") and shutil.which("rpmbuild"), "needs dpkg-deb and rpmbuild")
    def test_linux_builds_deb_rpm_and_tarball(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = fake_bundle(root)
            out = root / "out"
            argv = ["package_desktop.py", "--version", "0.3.0-rc.1", "--bundle", str(bundle), "--output", str(out)]
            arch = package_desktop.ARCHES[package_desktop.platform.machine()]
            with patch.object(sys, "argv", argv), patch.object(package_desktop.platform, "system", return_value="Linux"):
                package_desktop.main()
            base = f"voxbridge-0.3.0-rc.1-linux-{arch}"
            self.assertEqual(sorted(p.name for p in out.iterdir()), [base + ".deb", base + ".rpm", base + ".tar.gz"])
            info = subprocess.check_output(["rpm", "-qpi", str(out / (base + ".rpm"))], text=True)
            self.assertIn("0.rc.1", info)
            files = subprocess.check_output(["rpm", "-qpl", str(out / (base + ".rpm"))], text=True)
            self.assertIn("/opt/voxbridge/VoxBridge", files)
            self.assertIn("/usr/bin/voxbridge", files)
            listing = subprocess.check_output(["dpkg-deb", "-c", str(out / (base + ".deb"))], text=True)
            self.assertIn("opt/voxbridge/VoxBridge", listing)

    def test_windows_portable_exe_is_published_next_to_zip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = fake_bundle(root)
            (bundle / "VoxBridge.exe").write_text("exe")
            portable = root / "portable.exe"; portable.write_text("single")
            out = root / "out"
            argv = ["package_desktop.py", "--version", "0.3.0", "--bundle", str(bundle),
                    "--portable-exe", str(portable), "--output", str(out)]
            with patch.object(sys, "argv", argv), patch.object(package_desktop.platform, "system", return_value="Windows"), \
                 patch.object(package_desktop.platform, "machine", return_value="ARM64"):
                package_desktop.main()
            self.assertEqual(sorted(p.name for p in out.iterdir()),
                             ["voxbridge-0.3.0-windows-arm64.exe", "voxbridge-0.3.0-windows-arm64.zip"])


if __name__ == "__main__":
    unittest.main()
