"""Provider helper contracts that need no model files."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from voxbridge.providers import ProviderError, asr_threads, hex_transcribe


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


class HexTranscribeTest(unittest.TestCase):
    def test_transcribe_uses_fallback_binary_when_path_is_minimal(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            bindir = home / ".local/bin"
            bindir.mkdir(parents=True)
            fake = bindir / "hex"
            fake.write_text("#!/bin/sh\nexit 0\n")
            fake.chmod(0o755)
            audio = home / "clip.wav"
            audio.write_bytes(b"RIFFxxxxWAVEfmt ")
            run = Mock(returncode=0, stdout=" hola mundo \n")
            with patch("voxbridge.providers.shutil.which", return_value=None), \
                 patch("voxbridge.providers.Path.home", return_value=home), \
                 patch("voxbridge.providers.subprocess.run", return_value=run) as spy:
                self.assertEqual(hex_transcribe(audio), "hola mundo")
            argv = spy.call_args.args[0]
            # The resolved fallback path is spawned, never the bare name.
            self.assertEqual(argv[0], str(fake))
            self.assertEqual(argv[1:], ["transcribe", str(audio)])

    def test_transcribe_fails_closed_without_binary_or_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp).resolve() / "empty"
            empty.mkdir()
            audio = empty / "clip.wav"
            audio.write_bytes(b"RIFFxxxxWAVEfmt ")
            with patch("voxbridge.providers.shutil.which", return_value=None), \
                 patch("voxbridge.providers.Path.home", return_value=empty), \
                 patch("voxbridge.providers.HEX_BIN_CANDIDATES", ()):
                with self.assertRaisesRegex(ProviderError, "unavailable"):
                    hex_transcribe(empty / "missing.wav")
                with patch("voxbridge.providers.subprocess.run") as spy:
                    with self.assertRaisesRegex(ProviderError, "unavailable"):
                        hex_transcribe(audio)
                    spy.assert_not_called()

    def test_transcribe_reports_child_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            bindir = home / ".local/bin"
            bindir.mkdir(parents=True)
            fake = bindir / "hex"
            fake.write_text("#!/bin/sh\nexit 0\n")
            fake.chmod(0o755)
            audio = home / "clip.wav"
            audio.write_bytes(b"RIFFxxxxWAVEfmt ")
            with patch("voxbridge.providers.shutil.which", return_value=None), \
                 patch("voxbridge.providers.Path.home", return_value=home), \
                 patch("voxbridge.providers.subprocess.run",
                       return_value=Mock(returncode=1, stdout="", stderr="boom")):
                with self.assertRaisesRegex(ProviderError, "transcription failed"):
                    hex_transcribe(audio)


if __name__ == "__main__":
    unittest.main()