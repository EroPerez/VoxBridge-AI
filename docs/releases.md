# Compiled distributions

The **Compiled multiplatform release** workflow (.github/workflows/release.yml)
builds the actual Studio application on its target host with CPython 3.12
embedded by PyInstaller. No separate Python or source checkout is required
to launch the desktop bundle. The frozen executable dispatches the same
child audio, speech, model-install and signaling commands as the source app.

## Trigger

- Actions → Compiled multiplatform release → Run workflow → enter a version
  (e.g. 0.3.0-rc.1). This builds and uploads artifacts, without creating a release.
- To create a GitHub Release from reviewed code on main:

```sh
git switch main
git pull --ff-only
git tag -a v0.3.0-rc.1 -m "VoxBridge AI 0.3.0 release candidate"
git push origin v0.3.0-rc.1
```

The Linux, Windows and Android build and smoke jobs must succeed before a draft release
is created. The jobs on macOS runners (both desktop architectures and iOS) are
best-effort, see below.
The version is taken from the tag. SHA256SUMS.txt accompanies every asset.
The workflow refuses to replace an existing release; review and publish the draft
in GitHub Releases. Tags with a suffix (`v0.3.0-rc.1`) are marked as pre-releases.
The repository is public; a release stays a draft until you publish it.

Release notes start with a fixed header (distribution caveats) followed by the
changelog GitHub generates from the merged pull requests since the previous tag,
grouped by label (`enhancement`/`feature` → New, `bug`/`fix` → Fixes,
`documentation` → Docs, everything else → Other changes). Configure the groups in
`.github/release.yml`; add the `skip-changelog` label to leave a PR out.

## Outputs

Assets are named `voxbridge-<version>-<os>-<arch>.<ext>` (the Windows installer is
`voxbridge-setup-<version>-windows-<arch>.exe`), the same scheme as the Hex releases.

| Platform | Assets |
|---|---|
| Linux x64 (glibc 2.35+, Ubuntu 22.04 build base) | `.deb`, `.rpm` and `.tar.gz` containing ELF executable and runtime |
| Linux arm64 (experimental) | `.deb`, `.rpm` and `.tar.gz` |
| Windows x64 | `voxbridge-setup-…-windows-x64.exe` installer, portable `.zip` (folder) and single-file portable `.exe` |
| Windows arm64 (experimental) | installer, `.zip` and portable `.exe` |
| macOS Intel | `.dmg` and `.zip` containing VoxBridge.app |
| macOS Apple Silicon | `.dmg` and `.zip` containing VoxBridge.app |
| Android | Installable universal debug APK if no signing secret, otherwise release-signed APK |
| iOS | Simulator .app ZIP; signed ad-hoc IPA for provisioned devices when signing configured |

The desktop bundles are built `--onedir` (a folder with the runtime) and every
package except the portable `.exe` is generated from it. The portable `.exe` is a
separate PyInstaller `--onefile` build: it is one file, but it unpacks itself to a
temporary folder on each launch, so it starts more slowly than the installed app.
Every tag release also builds the XTTS clone variants, and manual runs build them
when `clone_runtime` is set: separate installers bundling the optional Coqui XTTS
clone stack for Linux x64 (`voxbridge-<version>-linux-x64-clone.rpm/.deb/.tar.gz`),
Windows x64 (`voxbridge-setup-<version>-windows-x64-clone.exe` and
`voxbridge-<version>-windows-x64-clone.zip`; there is no portable `-clone` .exe)
and macOS Apple Silicon (`voxbridge-<version>-macos-arm64-clone.dmg/.zip`). The
artifacts are `release-<platform>-clone`. Model weights are still downloaded on
demand. macOS Intel has no clone variant because current torch publishes no
wheels for it. These legs are best-effort: a failed leg drops only its own
`-clone` files and the release job warns about it. GitHub rejects release assets
of 2 GiB or more, so an oversized clone file is left out of the release with a
warning and stays in the workflow artifacts.
The Linux native window forces software rendering by default
(`QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu`): QtWebEngine's GPU/Vulkan path
blanked the window on some drivers; set the variable yourself to override.
The clone variant collects Coqui's full transitive runtime closure
(`CLONE_COLLECTIONS`): rc.9 shipped partial directories for several
dependencies, which the import system read as namespace packages and broke
XTTS at runtime. `scripts/frozen_smoke.py --clone` imports the whole stack
through the frozen binary so packaging gaps fail CI, not user machines.
`.rpm` requires `pulseaudio-utils` and recommends `ffmpeg` (on Fedora-family
systems FFmpeg comes from RPM Fusion). The macOS `.zip` keeps the ad-hoc signature
and is the file a Homebrew cask or updater would consume.

### ARM64 builds

ARM64 builds are opt-in. GitHub's ARM runners (`ubuntu-22.04-arm`,
`windows-11-arm`) are not available to private repositories on standard plans, and a
job that waits for a runner that does not exist would hang the workflow. Set the
repository variable `ENABLE_ARM_BUILDS` to `true` (Settings → Secrets and variables →
Actions → Variables) to add them. They never block the release: if a leg fails, the
release continues without that platform's assets, and a platform that produced any
asset must have produced all of them. Python wheels for Windows ARM64 (for example
CTranslate2) may be missing; the leg then fails and the other assets are unaffected.
### macOS and iOS builds

Both macOS desktop builds and the iOS build run by default on every tag release but are
best-effort: GitHub's hosted macOS runners are capacity-constrained, and a job that
never acquires a runner (or fails) drops only its own assets. The release job then
warns, and the release notes list what is missing under "Not in this release". A macOS
platform that produced any asset must have produced all of them. The draft is still
created only after GitHub has finished or given up on those jobs. To add a missing
platform, publish a new tag; the workflow never adds files to an existing release.
Apple Silicon Macs can run the Intel build through Rosetta 2 when it was built.

Desktop packages are not developer-signed/notarized. Windows may show
SmartScreen and macOS Gatekeeper may block unsigned software. Do not bypass
security controls for untrusted downloads. Verify the SHA256 checksum against
the repository release. The iOS simulator app is not a device IPA.

## Running after installation

Desktop packages contain the Python interpreter, local model libraries, web UI,
audio adapter, default settings, cloud/signaling/vault libraries. FFmpeg and
host audio routing dependencies remain required, as do virtual audio cables on
macOS/Windows. Linux .deb declares the required FFmpeg/Pulse utilities.
The standalone desktop mode uses an authenticated local browser UI.

From a terminal, run the installed binary (Linux `voxbridge`, Windows
`VoxBridge.exe`, macOS `/Applications/VoxBridge.app/Contents/MacOS/VoxBridge`).
The executable supports these explicit commands:

```sh
voxbridge --install-models
voxbridge --verify-models
voxbridge --model-smoke
voxbridge --vb-run voxbridge.signaling --help
```

Replace `voxbridge` with the executable path on Windows/macOS. Model
downloads are explicit and use the same verified manifest installer as source.
Default config and model storage: Linux ~/.local/share/voxbridge (or
XDG_DATA_HOME), Windows %LOCALAPPDATA%/VoxBridge, macOS
~/Library/Application Support/VoxBridge. Upgrades never overwrite existing
profiles or models. The optional Coqui XTTS voice cloning runtime is not
included in the standard packages; use the `-clone` variant of your platform or the
documented source installation for that provider. No private audio or model weights are embedded.

## Mobile signing secrets

Configure repository Actions secrets (Settings → Secrets and variables → Actions).

Android: ANDROID_KEYSTORE_BASE64 (base64 keystore), ANDROID_KEYSTORE_PASSWORD,
ANDROID_KEY_ALIAS, ANDROID_KEY_PASSWORD. Keep the same signing key for upgrades.
With no key, the workflow creates an explicitly named debug-signed APK.

iOS: IOS_CERTIFICATE_P12_BASE64 (Apple Distribution .p12),
IOS_CERTIFICATE_PASSWORD, IOS_PROVISIONING_PROFILE_BASE64 (ad-hoc distribution
profile for com.voxbridge.mobile and registered devices), IOS_TEAM_ID.
With no certificate, the workflow only creates the simulator archive.
An ad-hoc IPA is not a general App Store release; TestFlight/App Store
distribution requires the appropriate Apple signing and upload process.

A complete CI run verifies the frozen model-library imports, conversion CLI,
platform adapter command and authenticated Studio startup. Full real model
inference and actual call routing, native device testing and production signing
are separate acceptance gates.
