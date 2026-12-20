"""Post-install readiness doctor.

Every piece the desktop needs, checked in one pass with the exact command that
fixes each gap. Required items fail the run (exit 1); optional ones only warn.
Run it any time:  .venv/bin/python scripts/check_install.py [--json]
"""
from __future__ import annotations

import argparse
import ctypes
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

REQUIRED = "required"
OPTIONAL = "optional"


class Item:
    def __init__(self, name, level, ok, detail="", fix=""):
        self.name = name
        self.level = level
        self.ok = ok
        self.detail = detail
        self.fix = fix

    def as_dict(self):
        return {"name": self.name, "level": self.level, "ok": self.ok,
                "detail": self.detail, "fix": self.fix}


def _tool(name):
    return shutil.which(name) is not None


def check_python():
    ok = (sys.implementation.name == "cpython"
          and sys.version_info[:2] in ((3, 11), (3, 12)))
    return Item("python", REQUIRED, ok,
                "%s %d.%d" % (sys.implementation.name, *sys.version_info[:2]),
                "Install CPython 3.11/3.12 and set VOXBRIDGE_PYTHON to it.")


def check_venv():
    venv = ROOT / ".venv"
    ok = venv.exists() and not venv.is_symlink()
    return Item("venv", REQUIRED, ok, str(venv),
                "Rerun the platform installer (scripts/install-*.sh|ps1).")


def check_pip():
    proc = subprocess.run([sys.executable, "-m", "pip", "check"],
                          capture_output=True, text=True)
    return Item("pip deps", REQUIRED, proc.returncode == 0,
                proc.stdout.strip() or proc.stderr.strip() or "consistent",
                "Rerun the installer; it reinstalls locks/local.txt.")


def check_ffmpeg():
    ok = _tool("ffmpeg")
    return Item("ffmpeg", REQUIRED, ok, "",
                "apt-get install ffmpeg | dnf install ffmpeg-free | brew install ffmpeg")


def check_platform_tools():
    if sys.platform.startswith("linux"):
        missing = [t for t in ("make", "c++", "pactl", "parec", "pacat") if not _tool(t)]
        ok = not missing
        fix = ("dnf install gcc-c++ make pulseaudio-utils | "
               "apt-get install build-essential pulseaudio-utils")
        return Item("linux tools", REQUIRED, ok, ", ".join(missing) or "present", fix)
    if sys.platform == "darwin":
        try:
            import sounddevice  # noqa: F401
            ok, detail = True, "sounddevice importable"
        except ImportError:
            ok, detail = False, "sounddevice missing"
        return Item("macos audio", REQUIRED, ok, detail,
                    "brew install portaudio && .venv/bin/pip install --require-hashes -r locks/macos.txt")
    dll = ROOT / "adapters" / "windows" / "build"
    has_dll = dll.exists() and any(dll.glob("*.dll"))
    return Item("windows native", REQUIRED, has_dll,
                "", "Run adapters/windows/build.ps1 from a VS Developer PowerShell.")


def check_native_core():
    if sys.platform == "win32":
        path = next(iter((ROOT / "adapters" / "windows" / "build").glob("*.dll")), None)
    else:
        path = ROOT / "build" / ("libvox_audio.dylib" if sys.platform == "darwin"
                                 else "libvox_audio.so")
    if not path or not path.exists():
        return Item("native core", REQUIRED, False, str(path),
                    "make shared (Linux/macOS) or build.ps1 (Windows).")
    try:
        lib = ctypes.CDLL(str(path))
        lib.vb_create.restype = ctypes.c_void_p
        lib.vb_create.argtypes = [ctypes.c_uint32]
        lib.vb_destroy.restype = None
        lib.vb_destroy.argtypes = [ctypes.c_void_p]
        handle = lib.vb_create(8)
        ok = bool(handle)
        if handle:
            lib.vb_destroy(handle)
        detail = "loads and creates the PCM core" if ok else "vb_create returned NULL"
    except OSError as exc:
        ok, detail = False, str(exc)
    return Item("native core", REQUIRED, ok, "%s: %s" % (path, detail),
                "Rebuild: make shared (Linux/macOS) or build.ps1 (Windows).")


def check_discovery():
    try:
        from voxbridge.studio import list_devices
        devices = list_devices()
        counts = "%d sources, %d sinks" % (len(devices["sources"]), len(devices["sinks"]))
        ok = True
    except Exception as exc:  # fail-closed message from the adapter
        ok, counts = False, str(exc)
    fix = ("Check the audio service (PipeWire/PulseAudio, CoreAudio, WASAPI) or the "
           "opt-in JACK backend (VOXBRIDGE_LINUX_BACKEND=jack).")
    return Item("device discovery", REQUIRED, ok, counts, fix)


def check_system_output():
    try:
        from voxbridge import system_output
        cap = system_output.capability()
        return Item("default output", OPTIONAL, cap["available"],
                    cap["reason"] or "available",
                    "Experimental on this platform; pending hardware validation.")
    except Exception as exc:
        return Item("default output", OPTIONAL, False, str(exc), "")


def check_models():
    path = ROOT / "models"
    ok = path.exists() and any(path.iterdir()) if path.exists() else False
    return Item("local models", OPTIONAL, ok, str(path) if ok else "not installed",
                ".venv/bin/python scripts/install_models.py --download")


def collect():
    return [check_python(), check_venv(), check_pip(), check_ffmpeg(),
            check_platform_tools(), check_native_core(), check_discovery(),
            check_system_output(), check_models()]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="machine-readable report")
    args = parser.parse_args(argv)
    items = collect()
    failed = [i for i in items if not i.ok and i.level == REQUIRED]
    if args.json:
        print(json.dumps([i.as_dict() for i in items], indent=1))
        return 1 if failed else 0
    for item in items:
            mark = "OK " if item.ok else ("MISS" if item.level == REQUIRED else "opt")
            print("[%s] %-16s %s" % (mark, item.name, item.detail))
            if not item.ok and item.fix:
                print("       fix: %s" % item.fix)
    if failed:
        print("\nInstall incomplete: %d required check(s) failed." % len(failed),
              file=sys.stderr)
        return 1
    optional = [i for i in items if not i.ok]
    if optional:
        print("\nReady (optional gaps: %s)." % ", ".join(i.name for i in optional))
    else:
        print("\nReady.")
    return 0


if __name__ == "__main__":
    sys.exit(main())