"""Shared paths and subprocess commands for source and frozen distributions."""
import os
from pathlib import Path
import shutil
import sys

SOURCE_ROOT = Path(__file__).resolve().parents[1]
MODULES = frozenset({
    "voxbridge", "voxbridge.studio", "voxbridge.desktop_window", "voxbridge.path_picker", "voxbridge.windows_devices",
    "voxbridge.pronunciation", "voxbridge.speech_preview", "voxbridge.offline",
    "voxbridge.signaling", "voxbridge.voice_vault", "voxbridge.history", "voxbridge.mcp",
    "voxbridge.clone_download",
    "adapters.linux.bridge", "adapters.macos.bridge", "adapters.windows.bridge",
    "adapters.jack.bridge",
    "scripts.install_models", "scripts.model_smoke", "scripts.check_model_stack",
    "scripts.check_clone_stack", "scripts.install_clone",
    "scripts.create_phoneme_model",
    "ctranslate2.converters.opus_mt",
})


def frozen():
    return bool(getattr(sys, "frozen", False))


def resources():
    return Path(sys._MEIPASS) if frozen() else SOURCE_ROOT


def data_root():
    if not frozen():
        return SOURCE_ROOT
    override = os.environ.get("VOXBRIDGE_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "VoxBridge"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/VoxBridge"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "voxbridge"


def initialize_data():
    """Copy only missing example profiles; never overwrite user models/configs."""
    root = data_root()
    # The model tree must exist from the first launch, not only after a download.
    (root / "models").mkdir(mode=0o700, parents=True, exist_ok=True)
    if not frozen():
        return root
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    config = root / "configs"
    config.mkdir(mode=0o700, exist_ok=True)
    for source in (resources() / "configs").glob("*.json"):
        destination = config / source.name
        try:
            with destination.open("xb") as target, source.open("rb") as src:
                shutil.copyfileobj(src, target)
        except FileExistsError:
            pass
    if sys.platform == "darwin":
        os.environ["PATH"] = os.environ.get("PATH", "") + ":/opt/homebrew/bin:/usr/local/bin:/usr/bin"
    return root


def command(module, *args):
    if module not in MODULES:
        raise ValueError("Unsupported VoxBridge child module")
    if frozen():
        return [sys.executable, "--vb-run", module, *map(str, args)]
    if module.startswith("adapters.") or module.startswith("scripts."):
        return [sys.executable, str(SOURCE_ROOT / (module.replace(".", "/") + ".py")), *map(str, args)]
    return [sys.executable, "-m", module, *map(str, args)]


def external_env():
    """Don't leak the frozen Linux loader path into system FFmpeg/Pulse/Hex."""
    if not frozen() or not sys.platform.startswith("linux"):
        return None
    env = os.environ.copy()
    original = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if original is None:
        env.pop("LD_LIBRARY_PATH", None)
    else:
        env["LD_LIBRARY_PATH"] = original
    return env
