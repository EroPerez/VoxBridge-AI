import json
from pathlib import Path
import tempfile
import unittest
from voxbridge.manifest import sha256,verify_manifest
class ManifestTests(unittest.TestCase):
    def test_hash_and_tamper(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/"model.bin";p.write_bytes(b"fixture")
            (root/"manifest.json").write_text(json.dumps({"files":{"model.bin":sha256(p)}}))
            self.assertEqual(len(verify_manifest(root)["files"]),1)
            p.write_bytes(b"tamper")
            with self.assertRaises(ValueError):verify_manifest(root)
    def test_escape_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/"manifest.json").write_text(json.dumps({"files":{"../outside":"0"*64}}))
            with self.assertRaises(ValueError):verify_manifest(root)
