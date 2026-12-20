# Install VoxBridge Studio on desktop

Use **CPython 3.12** (3.11 also supported). Python 3.13 and newer are
not qualified for the complete model stack. Keep the system Python unchanged.
The scripts choose a supported interpreter, create a project-local .venv,
install the pinned model libraries from `locks/` with hash verification
(see [locks/README.md](../locks/README.md)), check native imports and compile
the audio adapter.

## One-line install

Linux and macOS (the script detects which):

```sh
curl -fsSL https://raw.githubusercontent.com/EroPerez/VoxBridge-AI/main/scripts/install.sh | sh -s -- --system-deps --models
```

Windows PowerShell:

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/EroPerez/VoxBridge-AI/main/scripts/install.ps1))) -SystemDeps -Models
```

The source goes to `~/VoxBridge-AI` (change with `--dir` / `-Dir`); rerun the
command to update. The options are those of the platform installers below.

Those URLs work only while the repository is public. While it is private,
authenticate with GitHub CLI, which also gives git the clone credentials:

```sh
gh auth login && gh auth setup-git
gh api -H "Accept: application/vnd.github.raw" repos/EroPerez/VoxBridge-AI/contents/scripts/install.sh | sh -s -- --system-deps --models
```

```powershell
gh auth login; gh auth setup-git
$script = (gh api -H "Accept: application/vnd.github.raw" repos/EroPerez/VoxBridge-AI/contents/scripts/install.ps1) -join "`n"
& ([scriptblock]::Create($script)) -SystemDeps -Models
```

## Manual install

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

The locked dependencies are resolved for a macOS 14 (Sonoma) deployment target,
which is the floor for current torch wheels. On older macOS the clone and
phoneme locks fail with a clear "no matching distribution" error instead of
silently installing outdated, vulnerable versions; upgrade macOS to use them.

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

## Model installation returns HTTP 404

The old OPUS English/Spanish archives dated 2020-08-18 were removed upstream.
Update to a version with the pinned 2021-02-19 model archives and rerun your
platform installer with the same options. For Linux, for example:

```sh
git pull --ff-only
bash scripts/install-linux.sh --models
```

Add the same optional flags you used previously. There is no need to remove
a compatible virtual environment or install system packages again. The model
installer checks archive SHA-256 before conversion, uses the Hugging Face cache
for recognition and voice files, and publishes the model directory only after
a successful integrity check. An incomplete first installation can be retried.
A previously installed model directory is never overwritten.

A successful native import check is not a full end-to-end model test.
Platform builds, physical audio routing, signed installers and complete model
inference remain distinct release acceptance gates.

## Readiness doctor

Every installer ends with `scripts/check_install.py`, a one-pass report of the
pieces the desktop needs: Python, the repo-local venv, pip consistency,
FFmpeg, platform audio tools, the compiled native PCM core (loaded and
exercised, not just present), backend device discovery, the default-output
capability and the local model bundle. Required gaps fail the install with the
exact command that fixes each one; optional gaps (models, default output on
experimental platforms) only warn.

Run it any time, standalone:

```bash
.venv/bin/python scripts/check_install.py          # human report
.venv/bin/python scripts/check_install.py --json   # machine-readable
```

A source install is complete when the doctor prints `Ready.`; anything else
names the missing piece and its fix instead of failing later at runtime.
