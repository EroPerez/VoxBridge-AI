"""Install and verify the optional NeuTTS voice-cloning engine in the .venv."""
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
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from voxbridge.providers import missing_xtts_packages
    missing = missing_xtts_packages()
    if missing:
        raise RuntimeError("NeuTTS: falta " + ", ".join(missing) +
                           ". Ejecuta python -m scripts.install_clone en la .venv del proyecto.")
    # Separate process: catches native-library and lazy import failures,
    # without loading weights or downloading models.
    code = (
        "from neutts import NeuTTSMini;"
        "print('Verifying: NeuTTS imports OK')"
    )
    try:
        subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True)
    except subprocess.CalledProcessError:
        raise RuntimeError("NeuTTS: los paquetes están presentes pero la importación falló. "
                           "NeuTTS Mini 1 necesita un CPU con AVX2 (x86-64) o Armv8.2.") from None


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
        print("Install failed: " + str(exc), file=sys.stderr)
        sys.exit(1)