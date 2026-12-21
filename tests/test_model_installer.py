import json
import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import zipfile

from scripts import install_models as installer
from voxbridge.manifest import verify_manifest


def make_bundle(root, files, component="whisper-base"):
    """Minimal manifest + files with valid hashes and license provenance."""
    root.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        hashes[name] = hashlib.sha256(data).hexdigest()
    manifest = {"files": hashes, "repositories": {},
                "licenses": [{"component": component, "source": "https://example.com/pkg.tar",
                              "artifacts": sorted(files), "components": [component]}]}
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


class Response(io.BytesIO):
    def geturl(self):
        return installer.OPUS_MODELS["en-es"][0]


class ModelInstallerTests(unittest.TestCase):
    def test_pinned_bilingual_archives(self):
        self.assertEqual(set(installer.OPUS_MODELS), {"en-es", "es-en"})
        for pair, (url, digest) in installer.OPUS_MODELS.items():
            self.assertIn("opus-2021-02-19.zip", url, pair)
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
        for revision in installer.HF_REVISIONS.values():
            self.assertRegex(revision, r"^[0-9a-f]{40}$")

    def test_archive_integrity(self):
        data = b"model weights"
        url = installer.OPUS_MODELS["en-es"][0]
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "translation.zip"
            with patch.object(installer.urllib.request, "urlopen", return_value=Response(data)):
                installer.download_archive("en-es", url, hashlib.sha256(data).hexdigest(), archive)
            self.assertEqual(archive.read_bytes(), data)
            archive.unlink()
            with patch.object(installer.urllib.request, "urlopen", return_value=Response(data)):
                with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
                    installer.download_archive("en-es", url, "0" * 64, archive)

    def test_download_verifies_tls_with_bundled_cas(self):
        data = b"model weights"
        url = installer.OPUS_MODELS["en-es"][0]
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "translation.zip"
            with patch.object(installer.urllib.request, "urlopen", return_value=Response(data)) as opened:
                installer.download_archive("en-es", url, hashlib.sha256(data).hexdigest(), archive)
        context = opened.call_args.kwargs["context"]
        self.assertIsInstance(context, installer.ssl.SSLContext)
        self.assertEqual(context.verify_mode, installer.ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    def test_http_error_identifies_model_and_url(self):
        url = installer.OPUS_MODELS["es-en"][0]
        error = HTTPError(url, 404, "Not Found", None, None)
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "translation.zip"
            with patch.object(installer.urllib.request, "urlopen", side_effect=error):
                with self.assertRaises(RuntimeError) as ctx:
                    installer.download_archive("es-en", url, "0" * 64, archive)
            self.assertIn("es-en", str(ctx.exception))
            self.assertIn(url, str(ctx.exception))
            self.assertIn("404", str(ctx.exception))
            self.assertFalse(archive.exists())

    def test_extract_keeps_license_and_checks_required_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "translation.zip"
            dest = root / "source"
            dest.mkdir()
            with zipfile.ZipFile(archive, "w") as z:
                for name in ("decoder.yml", "source.spm", "target.spm", "LICENSE"):
                    z.writestr(name, name)
            installer.extract_archive(archive, dest)
            self.assertEqual((dest / "LICENSE").read_text(), "LICENSE")
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("source.spm", "model")
            missing = root / "incomplete"
            missing.mkdir()
            with self.assertRaisesRegex(RuntimeError, "missing decoder.yml"):
                installer.extract_archive(archive, missing)

    def test_license_records_cover_staged_components(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            (stage / "whisper-base").mkdir()
            (stage / "whisper-base" / "model.bin").write_bytes(b"weights")
            (stage / "whisper-base" / "README.md").write_text("card")
            (stage / "whisper-base" / "LICENSE").write_text("MIT")
            for pair in installer.OPUS_MODELS:
                (stage / pair).mkdir()
                (stage / pair / "LICENSE").write_text("CC-BY")
            _, name = installer.VOICES[0]
            (stage / f"{name}.onnx").write_bytes(b"voice")
            (stage / f"{name}.onnx.json").write_text("{}")
            (stage / f"{name}.MODEL_CARD").write_text("voice card")
            records = installer.license_records(stage)
            by_component = {record["component"]: record for record in records}
            self.assertEqual(set(by_component), {"whisper-base", *installer.OPUS_MODELS, "piper-voices"})
            self.assertTrue(all(r["source"].startswith("https://") for r in records))
            self.assertEqual(by_component["whisper-base"]["artifacts"],
                             ["whisper-base/LICENSE", "whisper-base/README.md"])
            self.assertEqual(by_component["piper-voices"]["components"], [f"{name}.onnx", f"{name}.onnx.json"])
            self.assertTrue(all((stage / artifact).is_file()
                                for record in records for artifact in record["artifacts"]))

    def test_license_records_require_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            (stage / "whisper-base").mkdir()
            (stage / "whisper-base" / "model.bin").write_bytes(b"weights")
            with self.assertRaisesRegex(RuntimeError, "No license artifacts"):
                installer.license_records(stage)

    def test_verify_accepts_intact_and_rejects_tampered_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            make_bundle(root, {"whisper-base/model.bin": b"good"})
            verify_manifest(root)
            (root / "whisper-base/model.bin").write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                verify_manifest(root)

    def test_verify_rejects_manifest_traversal_and_missing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            make_bundle(root, {"whisper-base/model.bin": b"good"})
            manifest_path = root / "manifest.json"
            for bad in ("../evil.bin", "/etc/passwd", "whisper-base/..\\evil.bin"):
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                manifest["files"][bad] = "a" * 64
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "Invalid manifest entry"):
                    verify_manifest(root)
                manifest["files"].pop(bad)
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            (root / "whisper-base/model.bin").unlink()
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                verify_manifest(root)

    def test_import_rejects_tampered_source_and_symlinked_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            source = Path(tmp) / "source"
            make_bundle(source, {"whisper-base/model.bin": b"good"})
            (source / "whisper-base/model.bin").write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                installer.change_bundle(root, "import", component="whisper-base", source=source)
            self.assertFalse((root / "manifest.json").exists())
            # A symlink escaping the source bundle fails containment in verify.
            escaping = Path(tmp) / "escaping"
            make_bundle(escaping, {"whisper-base/model.bin": b"payload"})
            outside = Path(tmp) / "outside.bin"
            outside.write_bytes(b"payload")
            (escaping / "whisper-base/model.bin").unlink()
            (escaping / "whisper-base/model.bin").symlink_to(outside)
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                installer.change_bundle(root, "import", component="whisper-base", source=escaping)
            self.assertFalse((root / "manifest.json").exists())
            # An internal symlink still never gets copied: files are copied as content.
            linked = Path(tmp) / "linked"
            make_bundle(linked, {"whisper-base/model.bin": b"payload"})
            inside = linked / "whisper-base" / "payload.bin"
            inside.write_bytes(b"payload")
            (linked / "whisper-base/model.bin").unlink()
            (linked / "whisper-base/model.bin").symlink_to(inside)
            with self.assertRaisesRegex(ValueError, "Invalid managed file"):
                installer.change_bundle(root, "import", component="whisper-base", source=linked)
            self.assertFalse((root / "manifest.json").exists())

    def test_install_refuses_existing_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / "models"
            destination.mkdir()
            with patch.object(installer, "require_model_python"):
                with self.assertRaisesRegex(RuntimeError, "Destination exists"):
                    installer.install(destination)


if __name__ == "__main__":
    unittest.main()
