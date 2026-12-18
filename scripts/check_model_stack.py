"""Check actual native dependency imports before downloading large model files."""
import argparse
import importlib
import importlib.metadata
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from voxbridge.python_compat import require_model_python


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    require_model_python()
    packages = [("numpy", "numpy"), ("ctranslate2", "ctranslate2"),
                ("sentencepiece", "sentencepiece"), ("faster-whisper", "faster_whisper"),
                ("piper-tts", "piper"), ("onnxruntime", "onnxruntime")]
    for distribution, module in packages:
        try:
            importlib.import_module(module)
            print(f"{distribution}=={importlib.metadata.version(distribution)}")
        except (ImportError, OSError, RuntimeError) as exc:
            raise RuntimeError(f"Cannot load {distribution}: {exc}. Check Python 3.12 and platform native dependencies.") from exc
    from piper import PiperVoice
    if not callable(getattr(PiperVoice, "synthesize", None)):
        raise RuntimeError("Unsupported Piper synthesis API")
    print("Native model imports OK (model inference requires model_smoke.py)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
