"""Provider helper contracts that need no model files."""
import unittest
from unittest.mock import patch

from voxbridge.providers import ProviderError, asr_threads


class AsrThreadsTest(unittest.TestCase):
    def test_explicit_config_wins(self):
        self.assertEqual(asr_threads({"threads": 16}), 16)

    def test_auto_sizes_to_cores_capped_at_eight(self):
        with patch("voxbridge.providers.os.cpu_count", return_value=32):
            self.assertEqual(asr_threads({}), 8)
        with patch("voxbridge.providers.os.cpu_count", return_value=4):
            self.assertEqual(asr_threads({}), 4)
        with patch("voxbridge.providers.os.cpu_count", return_value=None):
            self.assertEqual(asr_threads({}), 4)

    def test_invalid_explicit_rejected(self):
        for bad in (0, 99, "x", object()):
            with self.assertRaises(ProviderError):
                asr_threads({"threads": bad})


if __name__ == "__main__":
    unittest.main()