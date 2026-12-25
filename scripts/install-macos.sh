#!/bin/sh
# macOS installation wrapper. No Homebrew bootstrap or driver install without opt-in.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
if [ "${1:-}" = "--help" ] || [ "${1:-}" = "-h" ]; then
    cat <<'HELP'
Usage: ./scripts/install-macos.sh [--system-deps] [--virtual-audio] [--models]
       [--pronunciation] [--voice-vault] [--clone] [--cloud] [--signaling] [--no-dependencies]
--system-deps    Install Python 3.12, FFmpeg, PortAudio and SpeexDSP via Homebrew.
--virtual-audio  Explicitly install BlackHole 2ch and 16ch via Homebrew.
--models         Download/verify local models and run model smoke.
--clone          Install the local voice-cloning engine (NeuTTS Mini 1, ligero).
Set VOXBRIDGE_PYTHON to a Python 3.11/3.12 executable if needed.
After installation: ./VoxBridge.sh
HELP
    exit 0
fi
[ "$(uname -s)" = Darwin ] || { echo "This installer requires macOS." >&2; exit 1; }
[ "$(id -u)" -ne 0 ] || { echo "Run as your regular user, not root." >&2; exit 1; }
system_deps=0
virtual_audio=0
remaining=""
for arg in "$@"; do
    case "$arg" in
      --system-deps) system_deps=1 ;;
      --virtual-audio) virtual_audio=1 ;;
      --models|--pronunciation|--voice-vault|--clone|--cloud|--signaling|--no-dependencies) remaining="$remaining $arg" ;;
      *) echo "Unknown installer option: $arg" >&2; exit 2 ;;
    esac
done
for prefix in /usr/local/bin /opt/homebrew/bin; do
    if [ -d "$prefix" ]; then PATH="$prefix:$PATH"; fi
done
export PATH
if [ "$system_deps" = 1 ] || [ "$virtual_audio" = 1 ]; then
    command -v brew >/dev/null 2>&1 || { echo "Install Homebrew from https://brew.sh/ first. No bootstrap performed automatically." >&2; exit 1; }
fi
if [ "$system_deps" = 1 ]; then
    if ! xcode-select -p >/dev/null 2>&1; then
        echo "Install Xcode command line tools with xcode-select --install, then rerun." >&2
        exit 1
    fi
    brew install python@3.12 ffmpeg portaudio speexdsp
fi
if [ "$virtual_audio" = 1 ]; then
    brew install --cask blackhole-2ch blackhole-16ch
fi
PY=""
if [ -n "${VOXBRIDGE_PYTHON:-}" ]; then
    PY=$VOXBRIDGE_PYTHON
else
    for candidate in python3.12 python3.11 python3; do
        if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; sys.exit(0 if sys.implementation.name == "cpython" and sys.version_info[:2] in ((3,11),(3,12)) else 1)'; then PY=$candidate; break; fi
    done
fi
[ -n "$PY" ] && "$PY" -c 'import sys,venv; sys.exit(0 if sys.implementation.name == "cpython" and sys.version_info[:2] in ((3,11),(3,12)) else 1)' || { echo "Install Python 3.11 or 3.12; set VOXBRIDGE_PYTHON if needed." >&2; exit 1; }
cd "$ROOT"
# shellcheck disable=SC2086
"$PY" scripts/install_desktop.py $remaining
printf '\nStart: %s/VoxBridge.sh\n' "$ROOT"
printf 'Grant microphone access and configure two independent virtual devices in Audio MIDI Setup. See docs/macos-audio.md.\n'
