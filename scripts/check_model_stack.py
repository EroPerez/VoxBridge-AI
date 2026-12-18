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
    parser.add_argument("--runtime-smoke", action="store_true", help="Check packaged native bridge and spawned worker without device capture")
    args = parser.parse_args()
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
    if args.runtime_smoke:
        import ctypes
        from voxbridge.runtime import data_root, resources
        from voxbridge.live import LiveProcessor
        from voxbridge.pipeline import Route
        if sys.platform.startswith("linux"):
            library = ctypes.CDLL(str(resources() / "build/libvox_audio.so"))
            if not getattr(library, "vb_create", None):
                raise RuntimeError("Missing native audio core symbol")
        elif sys.platform == "win32":
            library = ctypes.CDLL(str(resources() / "build/voxbridge-wasapi.dll"))
            if not getattr(library, "vb_windows_create", None):
                raise RuntimeError("Missing WASAPI symbol")
        elif sys.platform == "darwin":
            import sounddevice
        processor = LiveProcessor(data_root() / "configs/flite-en.json", False,
                                  [Route("en", "en", "original"), Route("en", "en", "mute")])
        try:
            frame = bytes(640)
            if processor.accept(0, frame) != frame or processor.accept(1, frame) != b"":
                raise RuntimeError("Packaged audio route isolation failed")
        finally:
            processor.close()
        print("Native bridge and spawned worker passed (no physical audio capture)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
