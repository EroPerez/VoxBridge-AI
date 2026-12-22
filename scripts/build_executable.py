"""Freeze VoxBridge and bundle local inference libraries, UI and native audio bridge."""
import argparse
import importlib.util
from pathlib import Path
import subprocess
import ssl
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from voxbridge.python_compat import require_model_python
from voxbridge.runtime import MODULES

# The clone stack (torch/Coqui) stays out of normal builds; the optional
# installer variant bundles it, so only the analysis exclusions change.
# Coqui's transitive pure-Python dependencies only reach PyInstaller's
# analysis through the clone stack; without explicit collection several of
# them land in _internal as partial directories (no __init__.py), which the
# import system then treats as namespace packages (verified: rc.9 clone
# failed on packaging, numpy, certifi, monotonic_alignment_search, regex).
CLONE_COLLECTIONS = ("torch", "torchaudio", "torchcodec", "TTS", "coqui-tts-trainer",
                     "numpy", "scipy", "packaging", "typing-extensions", "tqdm", "anyascii",
                     "coqpit-config", "einops", "fsspec", "inflect", "ko-speech-tools",
                     "monotonic-alignment-search", "num2words", "pysbd", "certifi", "regex",
                     "soundfile", "audioread", "dateutil", "decorator", "joblib", "lazy_loader",
                     "sympy", "mpmath", "networkx", "filelock", "jinja2", "markupsafe",
                     "platformdirs", "pyparsing", "pooch", "threadpoolctl", "more_itertools",
                     "safetensors", "tokenizers", "transformers", "torchgen")
CLONE_METADATA = ("torch", "torchaudio", "torchcodec", "coqui-tts", "transformers")


def freeze_exclusions(clone):
    """PyInstaller --exclude-module list for a build with or without XTTS."""
    return ["tensorflow"] if clone else ["TTS", "torch", "tensorflow", "transformers"]


def clone_flags(clone):
    """Extra PyInstaller flags bundling the optional XTTS clone runtime."""
    flags = []
    if clone:
        for package in CLONE_COLLECTIONS:
            flags += ["--collect-all", package]
        for package in CLONE_METADATA:
            flags += ["--copy-metadata", package]
    return flags


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    parser.add_argument("--onefile", action="store_true",
                        help="Build one self-extracting executable (used for the portable Windows .exe)")
    parser.add_argument("--clone-runtime", action="store_true",
                        help="Bundle the optional XTTS/Coqui clone stack (clone installer variant)")
    args = parser.parse_args()
    require_model_python()
    target = args.dist.resolve()
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
           "--onefile" if args.onefile else "--onedir", "--console", "--name", "VoxBridge", "--distpath", str(target),
           "--workpath", str(ROOT / ("build/freeze-onefile" if args.onefile else "build/freeze")),
           "--specpath", str(ROOT / "build"),
           "--paths", str(ROOT)]
    for module in freeze_exclusions(args.clone_runtime):
        cmd += ["--exclude-module", module]
    cmd += clone_flags(args.clone_runtime)
    # Linux takes its icon from the .desktop entry; ELF files cannot embed one.
    if sys.platform in ("win32", "darwin"):
        cmd += ["--icon", str(ROOT / "packaging/icons" /
                              ("voxbridge.icns" if sys.platform == "darwin" else "voxbridge.ico"))]
    if sys.platform == "win32":
        cmd += ["--hide-console", "hide-early"]
    # Native window. Linux bundles Qt, which has no wheels for every architecture.
    cmd += ["--collect-all", "webview", "--copy-metadata", "pywebview"]
    if sys.platform.startswith("linux") and importlib.util.find_spec("PyQt6"):
        cmd += ["--hidden-import", "webview.platforms.qt", "--hidden-import", "qtpy.QtWebEngineWidgets"]
    for folder in ("configs", "voxbridge/ui", "voxbridge/mobile"):
        cmd += ["--add-data", f"{ROOT / folder}:{folder}"]
    cmd += ["--add-data", f"{ROOT / 'LICENSE'}:."]
    # Preserve a host Python's rejected-CA policy if it includes one.
    trust_policy = Path(ssl.__file__).with_name("codex-rejected-cas.pem")
    if trust_policy.is_file():
        cmd += ["--add-data", f"{trust_policy}:."]
    for module in sorted(MODULES | {"voxbridge.__main__"}):
        cmd += ["--hidden-import", module]
    for package in ("faster_whisper", "ctranslate2", "sentencepiece", "piper", "piper_tts",
                    "onnxruntime", "huggingface_hub", "keyring", "openai", "aiohttp", "segno", "zeroconf", "ifaddr"):
        cmd += ["--collect-all", package]
    for package in ("numpy", "faster-whisper", "ctranslate2", "sentencepiece",
                    "piper-tts", "onnxruntime", "huggingface-hub", "keyring", "openai", "aiohttp"):
        cmd += ["--copy-metadata", package]
    if sys.platform == "darwin":
        # Also emits VoxBridge.app, laid out so codesign accepts the bundled data files.
        cmd += ["--windowed", "--osx-bundle-identifier", "com.voxbridge.desktop"]
        cmd += ["--collect-all", "sounddevice", "--collect-all", "_sounddevice_data"]
    binaries = (["voxbridge-wasapi.dll", "voxbridge-wasapi.exe"] if sys.platform == "win32"
                else ["libvox_audio.so"] if sys.platform.startswith("linux") else [])
    for name in binaries:
        path = ROOT / "build" / name
        if not path.is_file():
            raise FileNotFoundError(f"Native audio adapter not built: {path}")
        cmd += ["--add-binary", f"{path}:build"]
    cmd += [str(ROOT / "scripts/desktop_entry.py")]
    (ROOT / "build").mkdir(exist_ok=True)
    subprocess.run(cmd, cwd=ROOT, check=True)
    if args.onefile:
        return  # No _internal folder to inspect; scripts/frozen_smoke.py exercises the binary.
    contents = target / "VoxBridge" / "_internal"
    # Never ship the build host's libstdc++: on the ubuntu-22.04 CI image it only
    # carries GLIBCXX_3.4.30, and the bundled copy shadows the host system's newer
    # one through the loader path. Fedora/Arch Mesa needs GLIBCXX_3.4.32+ for
    # libEGL_mesa/libgallium/libSPIRV-Tools, so a stale bundled copy breaks EGL,
    # GLX and Vulkan init at once (native window never renders). Every supported
    # system provides its own libstdc++, as PyInstaller assumes by default.
    for stale in contents.glob("libstdc++.so.6*"):
        stale.unlink()
    if not any((contents / package / "espeak-ng-data" / "phontab").is_file()
               for package in ("piper_tts", "piper")):
        raise RuntimeError("Frozen Piper is missing espeak-ng-data/phontab")
    if args.clone_runtime and not ((contents / "torch").is_dir() and (contents / "TTS").is_dir()):
        raise RuntimeError("Frozen clone runtime is missing torch or TTS")


if __name__ == "__main__":
    main()
