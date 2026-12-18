import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import zipfile

from scripts import install_models as installer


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


if __name__ == "__main__":
    unittest.main()
