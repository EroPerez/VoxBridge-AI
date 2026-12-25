#!/bin/sh
# Linux installation wrapper. System changes are opt-in.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
if [ "${1:-}" = "--help" ] || [ "${1:-}" = "-h" ]; then
    cat <<'HELP'
Usage: ./scripts/install-linux.sh [--system-deps] [--models] [--pronunciation]
       [--voice-vault] [--clone] [--cloud] [--signaling] [--no-dependencies]
--system-deps     Explicitly install packages using apt or dnf (sudo may prompt).
--models          Download and verify local AI models, then run real model smoke.
--clone           Install the local voice-cloning engine (NeuTTS Mini 1, ligero).
--no-dependencies Build only, no pip or model downloads.
Set VOXBRIDGE_PYTHON to a Python 3.11/3.12 executable if needed.
After installation: ./VoxBridge.sh
HELP
    exit 0
fi
[ "$(uname -s)" = Linux ] || { echo "This installer requires Linux." >&2; exit 1; }
[ "$(id -u)" -ne 0 ] || { echo "Run as your regular user, not root. --system-deps uses sudo when needed." >&2; exit 1; }
system_deps=0
# Keep supported options as arguments, not shell code.
remaining=""
for arg in "$@"; do
    case "$arg" in
      --system-deps) system_deps=1 ;;
      --models|--pronunciation|--voice-vault|--clone|--cloud|--signaling|--no-dependencies) remaining="$remaining $arg" ;;
      *) echo "Unknown installer option: $arg" >&2; exit 2 ;;
    esac
done
if [ "$system_deps" = 1 ]; then
    command -v sudo >/dev/null 2>&1 || { echo "sudo not available; install packages manually." >&2; exit 1; }
    if command -v apt-get >/dev/null 2>&1; then
        sudo apt-get update
        sudo apt-get install -y ffmpeg build-essential pulseaudio-utils libspeexdsp1 bubblewrap zenity
        if [ -z "${VOXBRIDGE_PYTHON:-}" ]; then
            found=0
            for version in 3.12 3.11; do
                if apt-cache show "python$version" "python$version-venv" >/dev/null 2>&1 &&
                   apt-cache show "python$version-venv" 2>/dev/null | grep -q '^Package:' &&
                   apt-cache show "python$version" 2>/dev/null | grep -q '^Package:'; then
                    sudo apt-get install -y "python$version" "python$version-venv"
                    found=1
                    break
                fi
            done
            if [ "$found" = 0 ]; then
                echo "No supported Python in this distro's apt repositories; using an existing compatible interpreter if available." >&2
            fi
        fi
    elif command -v dnf >/dev/null 2>&1; then
        sudo dnf install -y python3.12 ffmpeg-free gcc-c++ make pulseaudio-utils speexdsp bubblewrap zenity
    else
        echo "Automatic dependencies supported for apt/dnf only. Install Python 3.11/3.12, FFmpeg, C++/make, PulseAudio tools, SpeexDSP and Bubblewrap." >&2
        exit 1
    fi
fi
PY=""
if [ -n "${VOXBRIDGE_PYTHON:-}" ]; then
    PY=$VOXBRIDGE_PYTHON
else
    for candidate in python3.12 python3.11 python3; do
        if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; sys.exit(0 if sys.implementation.name == "cpython" and sys.version_info[:2] in ((3,11),(3,12)) else 1)'; then PY=$candidate; break; fi
    done
fi
[ -n "$PY" ] && "$PY" -c 'import sys,venv; sys.exit(0 if sys.implementation.name == "cpython" and sys.version_info[:2] in ((3,11),(3,12)) else 1)' || { echo "Install CPython 3.12 (or 3.11) alongside system Python; set VOXBRIDGE_PYTHON to its executable. On newer distros use an independently installed Python, e.g. uv python install 3.12." >&2; exit 1; }
cd "$ROOT"
# remaining contains only the explicit allowlisted flags above.
# shellcheck disable=SC2086
"$PY" scripts/install_desktop.py $remaining
printf '\nStart: %s/VoxBridge.sh\n' "$ROOT"
printf 'Audio devices: %s/.venv/bin/python adapters/linux/bridge.py devices\n' "$ROOT"
