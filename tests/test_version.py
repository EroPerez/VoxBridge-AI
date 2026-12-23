import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from voxbridge import version


class VersionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        version.app_version.cache_clear()
        self.addCleanup(version.app_version.cache_clear)

    def test_stamped_file_wins(self):
        (self.root / "VERSION").write_text("1.2.3\n", encoding="utf-8")
        with patch.object(version, "PACKAGE", self.root):
            self.assertEqual(version.app_version(), "1.2.3")

    def test_unknown_outside_a_checkout(self):
        with patch.object(version, "PACKAGE", self.root / "voxbridge"):
            self.assertEqual(version.app_version(), "")

    def test_release_environment_stamps_the_build(self):
        with patch.dict(os.environ, {"VERSION": "2.0.0-rc.1"}):
            self.assertEqual(version.build_version(self.root), "2.0.0-rc.1")


if __name__ == "__main__":
    unittest.main()
