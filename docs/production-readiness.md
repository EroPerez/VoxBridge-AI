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
- Per-channel bounded playback FIFO, four-second queued phrase start deadline
  (300 ms for raw paths), no playback of indefinitely queued speech. The
  deadline is for software submission, not calibrated loudspeaker output.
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

## Local pronunciation assessment

Install `requirements-pronunciation.txt`. Obtain a trusted, explicitly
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
pip install -r requirements-voice-vault.txt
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
