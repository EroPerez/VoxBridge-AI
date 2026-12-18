import json
from pathlib import Path
import tempfile
import unittest
from voxbridge.manifest import sha256,verify_manifest


def manifest(files, **extra):
    return {"files": files, **extra}


def license_record(artifacts, components, **extra):
    return {"component": "fixture", "source": "https://example.com/model",
            "artifacts": artifacts, "components": components, **extra}


class ManifestTests(unittest.TestCase):
    def write(self, root, data):
        (root/"manifest.json").write_text(json.dumps(data))

    def test_hash_and_tamper(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/"model.bin";p.write_bytes(b"fixture")
            lic=root/"LICENSE";lic.write_bytes(b"MIT fixture")
            self.write(root, manifest({"model.bin":sha256(p),"LICENSE":sha256(lic)},
                                      licenses=[license_record(["LICENSE"],["model.bin"])]))
            self.assertEqual(len(verify_manifest(root)["files"]),2)
            p.write_bytes(b"tamper")
            with self.assertRaises(ValueError):verify_manifest(root)

    def test_escape_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);self.write(root,manifest({"../outside":"0"*64}))
            with self.assertRaises(ValueError):verify_manifest(root)

    def test_missing_licenses_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/"model.bin";p.write_bytes(b"fixture")
            self.write(root, manifest({"model.bin":sha256(p)}))
            with self.assertRaisesRegex(ValueError,"missing license records"):verify_manifest(root)

    def test_component_without_license_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            files={}
            for name,content in (("model.bin",b"fixture"),("LICENSE",b"MIT fixture"),("voice.onnx",b"voice")):
                p=root/name;p.write_bytes(content);files[name]=sha256(p)
            self.write(root, manifest(files, licenses=[license_record(["LICENSE"],["model.bin"])]))
            with self.assertRaisesRegex(ValueError,"without license records"):verify_manifest(root)

    def test_license_artifact_must_be_hashed(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/"model.bin";p.write_bytes(b"fixture")
            self.write(root, manifest({"model.bin":sha256(p)},
                                      licenses=[license_record(["LICENSE"],"model.bin".split("."))]))
            with self.assertRaisesRegex(ValueError,"not covered by manifest hashes"):verify_manifest(root)

    def test_license_source_must_be_https(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/"model.bin";p.write_bytes(b"fixture")
            self.write(root, manifest({"model.bin":sha256(p)},
                                      licenses=[license_record(["model.bin"],["model.bin"],
                                                                source="http://example.com/model")]))
            with self.assertRaisesRegex(ValueError,"HTTPS"):verify_manifest(root)

    def test_unknown_component_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/"model.bin";p.write_bytes(b"fixture")
            self.write(root, manifest({"model.bin":sha256(p)},
                                      licenses=[license_record(["model.bin"],["ghost"])]))
            with self.assertRaisesRegex(ValueError,"unknown model components"):verify_manifest(root)

    def test_empty_license_records_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/"model.bin";p.write_bytes(b"fixture")
            self.write(root, manifest({"model.bin":sha256(p)},licenses=[]))
            with self.assertRaisesRegex(ValueError,"missing license records"):verify_manifest(root)


if __name__ == "__main__":
    unittest.main()