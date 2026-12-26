# Historical test evidence

These entries describe earlier runs in their original environments. For the current implementation see [architecture](architecture.md), [CI runs](https://github.com/EroPerez/VoxBridge-AI/actions) and [hardware acceptance](hardware-validation.md).

## Bootstrap

- Local GNU g++ 14.2.0, C++17, warnings treated as errors.
- make test: 4 test groups passed (lifecycle and default mute, channel isolation, processed path and generation rejection, bounded queues/backpressure).
- ASAN_OPTIONS=detect_leaks=0 make sanitize: four groups passed with AddressSanitizer and UndefinedBehaviorSanitizer. LeakSanitizer could not run in this sandbox under ptrace.
- Synthetic PCM only. No real device, virtual audio driver, screen/call permission, ASR, TTS, voice cloning, mobile or cloud tests performed. No latency claims based on this evidence.

## F1-01 Linux adapter (experimental)
- make test library linux-adapter-test: 4 core groups and 7 Python tests passed.
- Tests cover real ctypes C ABI duplex routing, framing, capacity, explicit source validation, relocation detection, module ownership cleanup, refusal of remote fallback.
- ASAN_OPTIONS=detect_leaks=0 make sanitize: four groups passed.
- Live device command returned controlled error (no user-owned PulseAudio socket available). Real capture and routing are unverified.

## F1-02 Windows WASAPI prototype
- make test pcm-router-test linux-adapter-test: 4 core groups, 7 Linux adapter tests and portable PCM packet router suite passed.
- Portable router suite covers fragmented packets, independent routes, partial reads, silence, overflow, wrap and mode clear.
- MSVC/Windows SDK unavailable in local environment; WASAPI source has not been compiled or run. Windows CI job added but not executed.
- Hardware and driver tests remain pending.
- Portable PCM router rebuilt and passed AddressSanitizer and UndefinedBehaviorSanitizer; leak checking disabled due to sandbox limitations. Core sanitizer regression also passed.

## 0.2.0 functional CLI, Hex client, and Linux inference integration
- Executed real FFmpeg/libflite synthesis of "I can prepare the pull request today." Result: 2.485 s mono signed PCM WAV, 16 kHz, verified using ffprobe.
- 18 Python tests passed: 7 Linux adapter tests, 8 pipeline/privacy/synthesis tests, 3 Hex contract tests.
- 4 core C++ groups and portable PCM router suite passed.
- Hex protocol and inference orchestration tests use isolated test doubles; no actual Hex running, installed ASR/translation/Piper/XTTS weights, cloud API credentials or physical audio routes were available here. GUI display unavailable; source is syntax checked. No measured live latency.
- Explicit model installer and genuine model smoke workflow added. Installer verification fails closed if the bundle is missing; model downloads and smoke execution remain pending.
- Final local regression: 24 Python tests, 4 core C++ groups and portable PCM router suite passed. Strict namespace negative test confirmed no output when Bubblewrap cannot create the namespace. Manifest tests verify modified weights and traversal are rejected. These do not replace real audio/model/platform acceptance.

- Windows live DLL integration and portable Python routing test added; total 25 Python tests passed. Windows SDK execution remains pending. Earlier GitHub Actions model and audio runs failed without step results; log fetch returned BlobNotFound, so failure cause is unverified.

## Desktop production hardening (2026-12-18)
- 44 Python tests passed, including real SpeexDSP synthetic echo cancellation,
  real AES-GCM scrypt roundtrip and authentication failure, Linux memfd
  decrypted reference, structured phoneme CTC alignment (synthetic logits),
  bounded playback scheduling and Flask-free Studio HTTP security contracts.
- 4 native C++ audio-core groups and portable PCM router suite passed.
- Native SpeexDSP synthetic 500-frame echo test: 52.06 dB echo-return-loss
  enhancement over the final 100 frames. This is not a hardware result.
- FFmpeg/Flite synthetic benchmark: six English phrases; median 171.3 ms,
  interpolated p95 203.6 ms, max 204.9 ms synthesis on this CPU environment.
  No live end-to-end inference or Ryzen target hardware claim.
- Repo-local source installer --no-dependencies ran successfully, built/checked
  native Linux components and launched Studio help in the new Python environment.
- Isolated PulseAudio smoke attempted; the runtime blocked Unix audio server
  setup (socket operation not permitted), so real server/device duplex remains
  unverified. Target-host script and CI job added.
- ONNX phoneme weights, Whisper, Marian, Piper, XTTS, native credential vaults,
  Hex and API keys absent here; actual provider acceptance scripts remain to
  be run on configured target systems. Android/iOS native apps and platform
  signing are not implemented. Browser smoke remains unverified.

- Source ZIP integrity and checksum verified; extracted to a fresh directory,
  ran source installer --no-dependencies, compiled both native test binaries
  and generated actual 16 kHz WAV from the extracted package.
- Optional mobile signaling service: two real authenticated WebSocket tests
  executed locally, negotiated offer/answer/ICE and rejected unauthorized
  joins/arbitrary audio messages. No actual WebRTC media or mobile SDK build.
  Final Python regression: 46 tests passed.

## Real OS credential vault acceptance: meeting history + voice vault (2026-12-19)

- Executed on a Linux host with an unlocked Secret Service (keyring.backends.SecretService.Keyring), the native credential vault required by F4-02/F5-02.
- `voxbridge.history enroll --keyring-profile` stored a random 43-character key in the OS vault and created the encrypted SQLite store; `unlock_passphrase` retrieved it back through the real backend.
- A synthetic bilingual session (one transcript segment, 7-day retention) was sealed with AES-GCM/scrypt; the raw database file was verified to contain no plaintext transcript.
- The read-only MCP server ran over stdio authenticated with the real keyring profile: initialize, tools/list (2 read-only tools), meetings_list and meeting_get returned the stored transcript. No write or delete tools exist.
- Voice vault enrollment with a real keyring profile sealed a 3-second synthetic WAV (96,044 bytes); unsealing via the vault-stored secret recovered the exact RIFF audio.
- Cleanup verified: both keyring entries deleted (confirmed absent) and the database/temporary files removed; nothing persists on the host.
- Still pending: Studio live-call recording with real audio and model-loaded ASR on target hosts. Transcripts used here are synthetic.

## Meeting transcript exports (2026-12-26)

- Added `voxbridge.history export` (formats: txt, md, srt, vtt; `--mono` for original-only) rendering an unlocked session through the new `voxbridge/history_export.py`.
- 15 `tests/test_history.py` tests passed on this host (11 existing plus 4 new export tests): bilingual/plain/Markdown/subtitle rendering, fallback cue timing for segments without timestamps, empty-session exports, CLI overwrite refusal and locked-store refusal.
- Verified CLI demo output for all four formats from a synthetic encrypted session; subtitle timestamps derive from recorded segment times, and segments without timestamps are placed after the previous cue with a text-length estimate (15 chars/s, clamped 2–60 s).
- Export writes with exclusive creation (never overwrites) and prints only a bounded summary (path, format, session, segment count); transcript contents never reach the terminal.
- Still pending: Studio history browser and UI export; per-speaker exports depend on diarization (backlog F2-03).

## History search, batch import, AI summaries and the Studio history tab (2026-12-26)

- `voxbridge.history search` decrypts sessions one at a time in memory, matches case-insensitively in original and translated text, and returns bounded per-session excerpts (max 50 matches, 160 chars); locked stores refuse it and no plaintext index is written.
- `voxbridge.history import --input` now accepts batches of up to 50 recordings; providers load once, failures stay isolated per file as JSON-line results and the command exits non-zero on any failure.
- `voxbridge.summarize` renders an unlocked session to a model: loopback OpenAI-compatible endpoints (Ollama, LM Studio) are local by default, any other endpoint requires `--allow-cloud` plus a vendor-bound API key; prompts are customizable per profile, the 100k-char transcript cap and the output path are checked before the model call, and provider failures fail closed without touching the stored meeting. 12 tests in `tests/test_summarize.py`.
- Studio gained a "Historial de reuniones" tab: metadata-only listings without a key, transcripts only through the unlocked store, in-tab search and txt/md/srt/vtt downloads rendered server-side through the same `history_export` contract; delete asks for confirmation. Five HTTP contract tests cover list/get/search/export/delete, fail-closed validation and the 403 path.
- Browser-verified this session with headless Chromium (real Studio server): tab switch, list, open transcript, search findings, light theme and 390 px mobile with no console errors and no horizontal overflow; the repo smoke suite passes with the compact-mobile-header threshold updated for the seventh tab (sidebar 197 px). Full suite: 477 tests passed.
- Still pending: watched folders (F5-07), diarization (F2-03) and optional YouTube/URL transcription (F5-08).

## Watched folders (2026-12-26)

- `voxbridge.history watch` (new `voxbridge/watch_folders.py`) imports new recordings from allowlisted directories in the foreground: no daemon, no autostart, no network (providers load with cloud permission off), and the first scan only baselining existing files so they are never auto-imported.
- Stability gate (size + mtime equal across two scans), bounds (1-8 directories, `--max-files` 1-50 per cycle, `--max-size` 1-64 MiB), and filtering of hidden files, directories, non-audio extensions and symlinks escaping the allowlist. `--once` imports eligible files for cron/scripts; each file prints one bounded JSON line.
- `import_meeting` refactored onto the shared `transcribe_file` helper so watch and batch import keep identical per-file error isolation and consent gates; the 26 history tests still pass unchanged.
- 6 tests in `tests/test_watch.py`: once-mode import with cloud permission off, poll baseline-then-import flow, per-cycle cap warning, scan filtering (hidden/non-audio/oversized/symlink escape), locked-profile fail-closed (no database created), and guidance-style validation errors. Full suite: 483 tests passed.
- Still pending: diarization (F2-03) and optional YouTube/URL transcription (F5-08).

## Neutral incoming voice with cloned TTS (2026-12-26)

- Live sessions loaded one providers object for both routes, so a selected clone voice also synthesized the received translation in the user's own voice. `Route` now carries a `theirs` flag (set by all four platform bridges on the incoming route) and `pipeline.route_tts` selects `providers.tts_neutral` for that route when present.
- Clone profiles gain standard piper `voices` so the incoming route keeps a neutral voice: `create_clone_profile` writes them, `load_providers` builds `tts_neutral` only when the voice files exist, and the two existing data-root profiles (`clone-ero-voz`, `clone-martha-voz`) were migrated additively.
- 8 tests in `tests/test_route_voice.py`: outgoing uses the clone, incoming uses the neutral voice in both `process` and `process_stream`, fallback without neutral, direction default, neutral piper assembly with/without voice files, and created profiles carrying the voices map. Full suite: 491 tests passed.

## Live-call resilience: phrase failures no longer drop the call (2026-12-26)

- Investigation: two code paths stopped the whole live session (tearing down the virtual devices and dropping the call) on recoverable conditions: any per-phrase exception other than `TemporaryProviderError` (local TTS hiccups, decode bugs) escaped the worker loop into a fatal "error" result, and a request queue full for longer than `STALL_SECONDS` raised "Speech worker stalled; session stopped".
- Fix: the worker now degrades every phrase-level exception to an `unavailable` result with the existing exponential backoff, and a stalled queue drops the oldest queued phrase instead of stopping the session. Only initialization failures or a dead worker still stop it.
- Tests: `tests/test_live_resilience.py` (3 tests: fatal phrase errors keep the worker alive and report two `unavailable`s; a stalled queue drops the oldest phrase; a fresh backlog only skips the new phrase) plus two updated contracts in `tests/test_live_streaming.py`. Full suite passed.

## Virtual microphone is a real remapped source (2026-12-26)

- Investigation: the "default microphone" toggle failed with "El sistema no confirmó el cambio de micrófono". Live probes on PipeWire 1.6.12 showed why: `pactl set-default-source` on a null-sink monitor exits 0 but silently has no effect, while a real hardware source and a `module-remap-source` are both accepted. `module-null-source` does not exist in PipeWire-Pulse at all. The same remap topology is already used by `voxbridge/meeting_mic.py` and by the Seamless Driver virtual devices.
- Fix: the Linux bridge now creates the virtual microphone as a null sink written by `send_to_call` plus a `module-remap-source` (`channels=1 channel_map=mono`) mirroring the sink's monitor; meeting apps capture the remapped source (printed as `voxbridge_*_microphone`, no `.monitor`), which PipeWire accepts as the system default source. Verified live: monitors rejected, remapped sources accepted as default, and a 1 kHz tone written to the sink is captured from the remapped source in real time (max abs 11929 of 12000).
- Tests: new call-mode wiring test (virtual sink + remap source + spawn targets + `call_routes` event without `.monitor`), remap-module cleanup test, and contract updates in the Studio/system-output fixtures and the browser smoke script. Full suite passed (496 tests).

## Default-device confirmation waits for PipeWire (2026-12-26)

- The unique-name fix did not eliminate the user's failure: Studio read the default immediately after pactl acknowledged the request, before WirePlumber applied it. On the active session microphone, two of three direct probes returned the old source at 10 ms and the requested source at 68–69 ms.
- Linux setters now issue one write and wait up to two seconds for matching readback, for both source and sink and for restoration. Command failures propagate immediately; a successful command without confirmation still fails.
- Exercised the actual `Session.change_output` enable/disable path against the active session's endpoints: 10/10 cycles confirmed both defaults and restored both original devices. No physical audio was recorded.
- Regression coverage: delayed source/sink changes and restoration, bounded non-confirmation, and immediate command failure. Full suite: 500 tests OK (4 skipped).
- User requested removal of installation backups and no further backups. Removed `.rc16-clone2-backup`, `.rc17-clone-backup`, and `.rc19-collision-backup`; subsequent local installs must not create backups.

## Virtual microphone: unique endpoint names (2026-12-26, follow-up)

- Live testing of the remap-source build showed the toggle still failing, now with an explicit `pactl set-default-source failed: Fallo: No existe tal entidad`. Root cause: PipeWire node names are global, and the bridge had named both the internal null sink and the remapped source `voxbridge_*_microphone`. With duplicate node names the default-source lookup fails permanently. Controlled probes confirmed: colliding names always fail; distinct names are accepted. A second, transient effect: setting the default within milliseconds of loading the remap module silently no-ops until the node settles.
- Fix: the internal sink is now `voxbridge_*_mic_sink` (unique, never user-facing); `virtual_source` refuses names that collide with any existing sink/source and waits (up to 3 s) for the fresh node to appear in the listing, failing closed at session start instead of at toggle time. The user-facing microphone name stays `voxbridge_*_microphone`.
- Live verification with the fixed code: sink `voxbridge_*_mic_sink` + source `voxbridge_*_microphone`, `set-default-source` ACCEPTED, restore OK, `close()` leaves no session-owned modules. Full suite passed.

## Mute microphone in two-way calls + history guidance (2026-12-26)

- Icon-only microphone toggle (Studio and mobile call page). Studio sends a private stdin command to the session child; the bridge clears outgoing queues and acknowledges, and the UI shows only the engine-confirmed state. Incoming audio is untouched; stale outgoing synthesis/captions cannot return after unmute.
- History tab now explains how a meeting gets saved and shows the real database path (`/api/history-location`, does not create the DB).
- Evidence: tests/test_microphone.py, Studio and mobile browser smokes (muted state, errors, responsive), full suite 506 OK (4 skipped).

## Muted-microphone state design pass (2026-12-26)

- Design review follow-ups: Studio shows a warn-toned "Micrófono silenciado" chip beside the session pill and a warn pressed state (AA in both themes via `--warn-ink`); mobile uses a warn-filled button plus a banner above the actions. The toggle has a stable accessible name ("Mi micrófono") with `aria-pressed` for state, and is disabled with explanatory copy when the outgoing route is already in Silencio.
- Evidence: Studio and mobile browser smokes, full suite 506 OK (4 skipped).
