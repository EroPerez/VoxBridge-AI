from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from voxbridge.offline import command
from voxbridge.providers import ProviderError
ROOT=Path(__file__).resolve().parents[1]
class OfflineTests(unittest.TestCase):
    @patch("voxbridge.offline.sys.platform","linux")
    @patch("voxbridge.offline.shutil.which",return_value="/usr/bin/bwrap")
    def test_namespace_argv(self,_):
        cmd=command(ROOT/"configs/flite-en.json","speak",["--target","en","--text","hello","--output","voice.wav"])
        self.assertIn("--unshare-net",cmd)
        self.assertIn("--die-with-parent",cmd)
        self.assertIn("voxbridge",cmd)
    @patch("voxbridge.offline.sys.platform","linux")
    def test_reject_cloud_and_override(self):
        for config,args in ((ROOT/"configs/cloud.example.json",[]),(ROOT/"configs/flite-en.json",["--allow-cloud"]),(ROOT/"configs/flite-en.json",["--config","bad"])):
            with self.assertRaises(ProviderError):command(config,"speak",args)
    @patch("voxbridge.offline.sys.platform","linux")
    @patch("voxbridge.offline.shutil.which",return_value=None)
    def test_missing_isolation_fails_closed(self,_):
        with self.assertRaises(ProviderError):command(ROOT/"configs/flite-en.json","speak",[])
    @patch("voxbridge.offline.sys.platform","linux")
    def test_hex_cannot_be_isolated_through_host_loopback(self):
        with self.assertRaises(ProviderError):command(ROOT/"configs/hex.example.json","live",[])
