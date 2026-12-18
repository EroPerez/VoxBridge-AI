# VoxBridge AI

Local-first bidirectional speech assistant for desktop and mobile, independently integrated with [Hex](https://github.com/anomalyco/hex).

## Status: functional CLI and Linux integration (0.2.0)

The native audio core is implemented and tested with generated PCM, not yet connected to a physical device or a call. An experimental Linux PipeWire-Pulse adapter now routes audio using explicitly selected endpoints; hardware verification is pending. An experimental Windows WASAPI adapter is also present; it requires existing trusted virtual endpoints and has not been compiled on Windows yet. The CLI now supports real offline speech synthesis, configurable local ASR/translation/TTS, local Hex phrase transcription, explicit optional cloud inference and an authorized local XTTS adapter. Only built-in English synthesis and portable contracts have been executed here; install models and validate live audio on your machine. Audio capture requires explicit activation. See the [user guide](docs/user-guide.md).

### Compiled releases

See [binary releases](docs/releases.md) to generate Linux, Windows, macOS,
Android and iOS artifacts with GitHub Actions. A version tag builds and creates
a draft GitHub Release with checksums after every build succeeds.

### Install on Linux, macOS or Windows

Use **CPython 3.12** (3.11 also supported). Python 3.13+ is not qualified for the full model stack.

Linux:

```sh
bash scripts/install-linux.sh --system-deps --models
./VoxBridge.sh
```

macOS (Homebrew and Xcode command line tools required):

```sh
bash scripts/install-macos.sh --system-deps --virtual-audio --models
./VoxBridge.sh
```

Windows (PowerShell):

```powershell
.\scripts\install-windows.ps1 -SystemDeps -Models
.\VoxBridge.cmd
```

See the [desktop installation guide](docs/install-desktop.md) for optional
features, Python environment repair and virtual audio setup.

### Build and test

Requires a C++17 compiler and GNU Make.

```sh
make test
make sanitize      # ASan + UBSan on compatible hosts
make library
```

See [Linux audio setup](docs/linux-audio.md), [Windows audio setup](docs/windows-audio.md), [technical design](docs/architecture.md), [roadmap](docs/roadmap.md), [issue backlog](docs/backlog.json), and [test evidence](docs/test-evidence.md).

### Publish the backlog

Once the private GitHub repository exists and `gh auth login` is configured, run:

```sh
python3 scripts/publish_issues.py --repo EroPerez/voxbridge-ai --dry-run
python3 scripts/publish_issues.py --repo EroPerez/voxbridge-ai
```

This checks that the target is private and skips issues with matching stable IDs. Use `--update` to refresh existing issue bodies from the backlog notes. Do not run multiple publishers concurrently.

### Ownership

Private repository; project license not yet selected. External components retain their own licenses. No third-party model weights are bundled.

### VoxBridge Studio

Launch the local control interface with `python -m voxbridge.studio`.
It connects to the actual live audio and model pipeline, with device discovery,
route controls, bilingual captions, file processing, Hex, explicit local
transcript export and local/optional hybrid settings. Audio is never recorded;
an opt-in, encrypted meeting history with retention and a read-only MCP server
is documented in the [user guide](docs/user-guide.md). No web server is exposed
outside the host. See [the user guide](docs/user-guide.md) and
[macOS CoreAudio routing](docs/macos-audio.md) for requirements and validation
limits.

### Production hardening

See [production-readiness](docs/production-readiness.md) for the source
installer, optional SpeexDSP AEC, stage benchmarks, pronunciation comparison,
encrypted voice enrollment, and acceptance checks. A source candidate can be
installed with the platform scripts above on a supported
desktop host. Signing, real-device and native mobile acceptance are separate
release gates.

### VoxBridge Mobile

See [mobile application setup](docs/mobile-app.md) for the responsive WebRTC call client, Android/iOS app hosts, private inference and build instructions. Native device validation and fully handset-local inference remain pending.
