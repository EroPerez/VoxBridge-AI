# Production readiness and target-host acceptance

## Implemented hardening

- Optional native SpeexDSP AEC with a configurable 0–400 ms estimated render
  delay. It learns the acoustic echo path from the actual submitted playback
  PCM; it does not manufacture a reference from remote ASR. Install the trusted
  SpeexDSP runtime library on the host. AEC is opt-in and fails closed if the
  library is missing. A calibrated device delay is necessary: the current
  reference timing is software-estimated, not hardware timestamps. Keep
  headphones as the primary feedback prevention and re-test after device
  changes; no guarantee of acoustical echo removal in real rooms is claimed.
- Per-channel bounded playback FIFO with a four-second queued phrase start
  deadline (300 ms for raw paths). Stale or overflowing speech is dropped
  without stopping the session, started phrases finish, and streaming TTS
  chunks share their phrase's deadline. The deadline is for software
  submission, not calibrated loudspeaker output.
- Metrics per speech phrase: input and output duration, queue, ASR,
  translation, synthesis and post-segmentation inference latency. These
  numbers contain no speech content and are only held in memory in Studio.
- Local comparison of recognized IPA phonemes with time positions and
  insertion/deletion/substitution alignment. This is a pronunciation aid,
  not a validated clinical or language proficiency score.
- AES-256-GCM encrypted voice reference with scrypt-derived encryption key,
  explicit own/authorized voice enrollment, native OS credential vault
  integration, and deletion of the encrypted reference. Linux materializes
  plaintext in an anonymous memfd during XTTS inference; other platforms
  require explicit opt-in to a temporary plaintext file (crash remnants
  possible). No claim of secure erasure of backups or original recordings.
- Source release installer, reproducible Git ZIP and SHA-256, CI smoke jobs.
  No signed standalone installer or bundled proprietary drivers.
- Python dependency supply chain: the `requirements-*.txt` ranges resolve into
  pinned, hash-verified `locks/` files (every release-matrix target, SHA-256 of
  every PyPI file) that installers and CI install with `--require-hashes`;
  CI gates lock freshness, audits every locked version with pip-audit, and a
  weekly job refreshes the locks. Dependabot updates the range files only.
  Model weights remain pinned separately (revision + SHA-256 manifests).

## Python dependency supply chain

The `requirements-*.txt` files declare version ranges for humans. The machine-
checked resolution of those ranges lives in [`locks/`](../locks/README.md):
fully pinned entries with the SHA-256 of every PyPI file for each version, so
`python -m pip install --require-hashes -r locks/<name>.txt` verifies every
download. The desktop installer, the release build and the model-integration
CI all install from the locks, never from the ranges.

- **Generation.** `python scripts/update_locks.py` (or `make locks`) resolves
  every requirements file with uv for all six release-matrix targets (CPython
  3.11 on Linux/macOS/Windows, x64 and arm64; macOS is resolved with a 14.0
  deployment target, the floor for current torch wheels). Where a package resolves to
  different versions per target, each entry carries the environment marker of
  the targets it covers. A range file that is unsatisfiable on a target (for
  example torch ≥2.9 has no Intel macOS or Windows ARM64 wheels, so XTTS
  cloning cannot be installed there) is recorded in the lock header and
  installs there fail loudly, as with the range files. Every locked version is
  checked against PyPI `requires_python` for the newer supported minor (3.12);
  the CI install matrices validate the rest.
- **Freshness gate.** The `Dependency supply chain` workflow fails pull
  requests whose locks do not match their range files
  (`python scripts/update_locks.py --check` / `make lock-check`): a range
  change must ship with regenerated locks.
- **Vulnerability audit.** The same workflow flattens all locks (every
  platform marker) and fails on any OSV-known vulnerability in a locked
  version (`pip-audit`); packages locked at different versions in different
  feature locks (torch, onnxruntime, transformers, ...) are audited pin by
  pin.
- **Updates.** Dependabot (`.github/dependabot.yml`) opens weekly PRs for the
  range files and for GitHub Actions; it deliberately never touches the
  locks, whose names it cannot match, so a pinned hash can never be
  half-updated by a bot. A weekly scheduled job re-resolves the locks from the
  current ranges and opens a refresh PR for review.

Limitations: hash verification proves integrity against PyPI, not authorship —
there is no independent signing (PEP 458/sigstore) yet, and pip-audit only
knows published advisories. The locks pin the 3.11 floor; 3.12 installs are
covered by metadata checks and CI, not by a separate 3.12 resolution.

## Local pronunciation assessment

Install `locks/pronunciation.txt` (`pip install --require-hashes -r locks/pronunciation.txt`). Obtain a trusted, explicitly
reviewed ONNX CTC phoneme model with inputs named `input_values`, float32
16 kHz audio, output logits [1, frames, vocab], and vocabulary JSON mapping
phone string to contiguous integer ID including `<pad>` as blank. The
compatible contract is the export of the upstream
[Wav2Vec2 multilingual phoneme model](https://huggingface.co/facebook/wav2vec2-lv-60-espeak-cv-ft).
A compatible int8 export is documented at
https://huggingface.co/Alimehdi973/wav2vec2-espeak-onnx-int8. Review provenance
and license before use; third-party weights are not installed automatically.
Put `phonemes.onnx`, `vocab.json` and `manifest.json` with SHA-256 hashes in
a local directory. Include any external model data in the manifest; use
trusted assets, since hash verification is not a signature or model sandbox.

```sh
python -m voxbridge.pronunciation --model models/phonemes --reference reference.wav --attempt my-attempt.wav
```

Record the same 0.25–15 second phrase in each file. The result is a phoneme-level
comparison with time ranges, not a normative native-speaker score. Real
phoneme-recognizer model inference is pending target-host validation.

## Authorized encrypted voice profile

```sh
pip install --require-hashes -r locks/voice-vault.txt
python -m voxbridge.voice_vault enroll --input my-authorized-reference.wav --output models/my-voice.vbv --keyring-profile my-voice --confirm-authorized-voice
```

The generated random secret is stored in the native credential vault; this
requires a configured Windows/macOS/SecretService/KWallet backend.
Install XTTS separately, configure `configs/voice-vault.example.json` and
change its consent field only if authorized. Use `--confirm-authorized-voice`
on the acceptance script. Never use another person's voice without permission.
The original audio is not removed by enrollment.

```sh
python -m voxbridge.voice_vault delete --vault models/my-voice.vbv --keyring-profile my-voice --confirm-delete
```

## Source installation

Use CPython 3.12 or 3.11. See the [desktop installation guide](install-desktop.md)
for Linux, macOS and Windows wrappers, optional system dependencies and safe
recovery from an incompatible .venv. The wrappers never replace system Python.
Model download and driver installation are explicit.

Launch `VoxBridge.sh` (Linux/macOS) or `VoxBridge.cmd` (Windows). To build a
source kit without model weights, use `python scripts/package_release.py
--output voxbridge-source.zip` from a committed Git tree. The ZIP is not a
signed platform executable; OS code signing/notarization remains a separate
release process.

## Host acceptance commands

| Gate | Command | What it establishes |
|---|---|---|
| Local model chain | `python scripts/model_smoke.py` | Actual two-way ASR, translation, TTS output |
| Stage timing | `python scripts/benchmark.py` | Synthetic latency median/p95, lexical metrics |
| Linux audio server | `python scripts/pulse_duplex_smoke.py` | Private PulseAudio daemon, tone isolation, cleanup |
| Echo delay | `python scripts/calibrate_echo.py --source MIC --sink SPK` | Real loop delay for `--echo-delay-ms`; needs physical devices, quiet moment |
| Browser | `python scripts/studio_browser_smoke.py` | Chromium renders local UI, actual practice WAV |
| Hex | `python scripts/provider_acceptance.py --config configs/hex.example.json` | Genuine Hex transcription and local stages |
| XTTS | `python scripts/provider_acceptance.py --config configs/voice-vault.example.json --confirm-authorized-voice` | Actual cloned-voice audio generation (not identity fidelity) |
| Hybrid | `python scripts/provider_acceptance.py --config configs/cloud.example.json --allow-cloud` | Real API calls, synthetic fixtures only; may cost money |

The default fixture profile is the local installed bilingual model bundle.
Use only your own/authorized reference voices. Before a real customer meeting,
verify independent cables, no original audio leakage on processed routes,
two-party simultaneous speech, hotplug recovery, long-call CPU/thermal load,
clock drift, latency at the remote endpoint, pause/stop behavior, and
consent. Run on actual Windows, Linux and macOS machines. Record evidence
before signing or tagging a production release. The pending hardware gates
(Windows, macOS, Android, iOS, AEC acoustic tuning) have turnkey checklists
with pass criteria and an evidence template in
[hardware-validation.md](hardware-validation.md).

## Mobile scope

The initial mobile application hosts and a real WebRTC/Web Audio client,
authenticated WebSocket signaling and optional personal-host local inference
are implemented. See [mobile-app.md](mobile-app.md) for deployment, builds
and limitations. This is not universal third-party call interception or
handset-local inference. Native application build/media/device validation
and release signing remain open.
