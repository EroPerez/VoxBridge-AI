"""Install and verify the optional XTTS engine in the repository's .venv."""
import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def check_environment():
    environment = ROOT / ".venv"
    if (environment.is_symlink() or sys.prefix == sys.base_prefix
            or Path(sys.prefix).resolve() != environment.resolve()):
        raise RuntimeError("Run the clone installer using this installation's .venv Python")


def verify():
    # Separate process: catches native-library and lazy XTTS import failures,
    # without loading weights, downloading models, or retaining torch in Studio.
    code = (
        "import torch, torchaudio;"
        "from torchcodec.decoders import AudioDecoder;"
        "from TTS.api import TTS;"
        "from TTS.tts.models.xtts import Xtts;"
        "print('Verifying: XTTS, PyTorch, Torchaudio and TorchCodec imports OK')"
    )
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify only; no downloads")
    args = parser.parse_args(argv)
    check_environment()
    if not args.check:
        subprocess.run([sys.executable, "-m", "pip", "install", "--require-hashes", "-r",
                        str(ROOT / "locks/clone.txt")], cwd=ROOT, check=True)
        subprocess.run([sys.executable, "-m", "pip", "check"], cwd=ROOT, check=True)
    verify()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print("Install failed: XTTS dependencies could not be installed or loaded in .venv: "
              + str(exc), file=sys.stderr)
        sys.exit(1)
