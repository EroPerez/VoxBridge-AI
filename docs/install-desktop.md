# Install VoxBridge Studio on desktop

Use **CPython 3.12** (3.11 also supported). Python 3.13 and newer are
not qualified for the complete model stack. Keep the system Python unchanged.
The scripts choose a supported interpreter, create a project-local .venv,
install the model libraries, check native imports and compile the audio adapter.

From the checked-out repository or extracted source ZIP:

## Linux (Debian/Ubuntu or Fedora)

```sh
bash scripts/install-linux.sh --system-deps --models --pronunciation --voice-vault --signaling
./VoxBridge.sh
```

On newer distributions whose package manager offers only Python 3.13+,
install CPython 3.12 independently. For example, if uv is already installed:

```sh
uv python install 3.12
VOXBRIDGE_PYTHON="$(uv python find 3.12)" bash scripts/install-linux.sh --system-deps --models
```

Use a normal user account; only the explicit system dependency step uses sudo.
See [Linux audio routing](linux-audio.md).

## macOS (Intel/Apple Silicon)

Install Homebrew and Xcode command line tools first (`xcode-select --install`).
Then:

```sh
bash scripts/install-macos.sh --system-deps --virtual-audio --models --pronunciation --voice-vault --signaling
./VoxBridge.sh
```

BlackHole installation is optional and explicit; grant microphone permission
and configure distinct devices as described in [macOS audio](macos-audio.md).

## Windows (x64)

From PowerShell with winget available:

```powershell
.\scripts\install-windows.ps1 -SystemDeps -Models -Pronunciation -VoiceVault -Signaling
.\VoxBridge.cmd
```

The installer discovers Python 3.12/3.11 and Visual Studio C++ Build Tools.
If installation changes PATH or requires a restart, reopen PowerShell and
rerun. Install trusted virtual audio cables separately and follow
[Windows audio routing](windows-audio.md).

## Existing incompatible environment

If .venv already uses Python 3.13+, close the app and rename the environment
without deleting it, e.g.:

```sh
mv .venv .venv-old
```

```powershell
Rename-Item .venv .venv-old
```

Then rerun the platform installer. This does not change model weights or
configuration. Never try to downgrade an existing virtual environment in place.
To select a specific Python use VOXBRIDGE_PYTHON (Linux/macOS) or
`-Python C:\path\to\python.exe` (Windows) on the platform installer.

The default installation does not download model weights. Pass --models
(-Models on Windows) to explicitly download, verify and smoke-test them.
The voice vault option installs encryption and keyring dependencies, not XTTS
weights or its separate runtime. Cloud is opt-in (--cloud / -Cloud).
For a build without downloads use --no-dependencies / -NoDependencies
without any optional flags.

A successful native import check is not a full end-to-end model test.
Platform builds, physical audio routing, signed installers and complete model
inference remain distinct release acceptance gates.
