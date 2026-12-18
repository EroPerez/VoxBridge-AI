# Technical design v0.1 — VoxBridge AI

## 1. Product and scope
An independent local-first companion for calls, including native desktop and mobile apps. It can provide incoming original/translated captions, incoming translated audio, outgoing speech translation, pronunciation-normalized speech using a user-authorized voice profile, optional grammar improvement, and meeting history. It must not impersonate others or covertly record calls. Any capture is visible, opt-in and limited to the selected source. Real-time here means incremental phrases, not zero delay.

Desktop supports existing meeting clients by system-approved audio routes. Mobile initially supports in-app VoIP (WebRTC and signaling), not injection in arbitrary cellular or third-party calls. External mobile integration only where a documented public API permits it. No root/jailbreak or permission bypass.

## 2. Component architecture
```mermaid
flowchart TD
  MIC[Physical mic] --> A[Platform audio adapter]
  CALL[Selected call audio] --> B[Platform audio adapter]
  A --> C[Channel MIC PCM engine]
  B --> D[Channel REMOTE PCM engine]
  C --> E[VAD / ASR stream outgoing]
  D --> F[VAD / ASR stream incoming]
  E --> G[Translation or pronunciation normalization]
  F --> H[Original captions and optional translation]
  G --> I[TTS / consented voice profile]
  H --> J[Optional neutral TTS]
  I --> K[Virtual microphone / VoIP send]
  J --> L[Headphones / VoIP playback]
  H --> M[Caption overlay]
  E --> N[Optional consented meeting store]
  F --> N
  HEX[Hex local API / CLI / MCP] <--> E
  HEX <--> F
  N --> O[Meeting export / search]
```

Native C++17 audio core with C ABI, no external dependencies. Rust orchestration and Tauri/React/TypeScript desktop, shared UI and Rust/C bindings for mobile, Kotlin/Swift platform services. C++ is chosen for the initial tested core (available compiler and native portability); Rust remains the application orchestration target. C ABI must be versioned before shipping. All inference providers are separate replaceable workers; avoid linking heavy model runtimes into a real-time callback.

## 3. Audio engine
Device layer enumerates and chooses source and endpoint IDs, validates sample rate/channel layouts, receives platform PCM, resamples with a tested anti-aliasing filter, timestamps using monotonic clock, handles hotplug and clock drift. Internal v0.1 PCM is signed 16-bit mono at 16 kHz, 320 samples per 20 ms frame. Production playback may use an independent negotiated sample rate (e.g. 48 kHz). Current single-owner engine handles two channels, bounded queues, channel/generation/sequence metadata, mode changes, drop counters, and silence on underrun. No locks, allocations or I/O after creation in the core steady state; its owner must not call it concurrently. Platform callback adapters must use preallocated SPSC queues and a separate engine thread. Current transformed-frame path is one-to-one; variable-duration TTS needs a dedicated output scheduler with segment IDs, cancellation generations and independent playback sample clocks.

Modes: MUTED (default), ORIGINAL (explicit raw bypass plus optional transcriber), PROCESSED (only synthesized output). Stop or switch clears pending frames. Emergency bypass is a deliberate user action; no automatic raw or cloud fallback. On device error mute first and show recoverable state. Separate remote and local routes prevent feedback; WebRTC AEC/NS/AGC evaluated using clean reference audio. Never feed processed playback to ASR recursively. AEC is not implemented in the bootstrap. Native routing tests must validate no original audio leakage and no feedback in full duplex, including Bluetooth.

### Platform adapters
| Platform | Capture | Output |
|---|---|---|
| Linux | PipeWire selected streams, microphone; portal when needed | dedicated virtual source and playback sink |
| Windows | WASAPI capture/loopback where supported, preferably selected process | signed virtual audio endpoint or user-installed compatible endpoint |
| macOS | CoreAudio/ScreenCaptureKit with permission | audio server plug-in/approved virtual device |
| Android | in-app AudioRecord / WebRTC audio path | WebRTC local send and remote playback |
| iOS | AVAudioSession / WebRTC audio path | WebRTC local send and remote playback |

Each adapter must expose negotiated format and capabilities, not claim support when unavailable. Windows driver signing/installation and macOS entitlements need separate release gates. Sources: [WASAPI](https://learn.microsoft.com/en-us/windows/win32/coreaudio/loopback-recording), [PipeWire loopback](https://docs.pipewire.org/page_module_loopback.html), [ScreenCaptureKit](https://developer.apple.com/documentation/ScreenCaptureKit), [Android restrictions](https://developer.android.com/media/platform/av-capture).

## 4. Inference and Hex
Provider capabilities: streaming/offline, supported language pairs, device/acceleration, privacy class, model size, install status. Interfaces: ASR start/append/end -> partial/final events; translator translate stable segment with glossary; pronunciation normalize original text without changing meaning; phonetic assessor compare time-aligned phonemes to target; TTS synthesize stable segment as streamed PCM; speaker profile enroll/delete with explicit consent. Preserve original text and offer optional correction suggestions rather than fabricating uncertain words. Separate pronunciation synthesis from actual phoneme assessment.

Hex adapter: discover a running local endpoint, authenticate via OS-protected secret, negotiate version and streaming capability, open one stream per channel, handle partial revisions and stable final events, timeout/cancel and reconnect with explicit failure state. Verify current API schema against pinned upstream release before coding; no guessed endpoints. CLI handles files only when user explicitly imports; MCP is read-only meeting metadata/transcripts. Never silently enable Hex recording or history. Alternative built-in ASR: whisper.cpp or sherpa-onnx. Translation: quantized OPUS-MT/CTranslate2; TTS: local supported models via sherpa-onnx; cross-language voice: evaluate OpenVoice V2 and licenses of all dependencies and weights. Optional local LLM for grammar, not required for translation. Initial languages EN/ES; other languages gated by model availability.

## 5. Real-time state and contracts
Session states IDLE -> STARTING -> ACTIVE -> STOPPING -> IDLE; device or worker failures -> DEGRADED/ERROR -> explicit recovery. Events have session ID, channel, epoch, sequence, monotonic timestamp; transcripts also carry segment ID, language, revision, final flag and confidence if available. Workers carry cancellation tokens and bounded queues; stale responses discarded by generation. Only committed segments reach TTS; captions may show partial revisions. Corrections opt-in, no semantic rewrite by default, protect names/acronyms with glossary. Playback uses word/phrase boundary cancellation, variable-length jitter buffer and adaptive backpressure; never replay overdue segments after mode switch. Audio processing target 16k ASR; synthesis playback determined by device. No blocking on audio callbacks.

## 6. Privacy and security
Profiles: local enforced offline (default), hybrid per-provider allowlist with explicit session opt-in, cloud optional. Local inference processes sandboxed with no egress; download and update process is separate, with pinned versions, hashes, explicit install; no implicit cloud fallback. App session must not capture unselected apps or devices. No raw audio persisted by default; diagnostics only counters, never transcript/audio content without explicit export. Session recording opt-in with visible indicator and participant notice/permission as appropriate. Voice enrollment only user's own or expressly authorized speaker; distinguish generated speech and include clear disclosure; allow revocation/deletion. Store encryption keys in OS keystore; encrypt sensitive local meeting/voice storage, scoped localhost API auth, no listening on LAN by default. Local privacy excludes the call service itself, which still transports the audio delivered to it. Threats: loopback endpoint abuse, stale audio leakage, malicious model/worker, transcript injection, unauthorized recording, voice misuse, accidental external egress; test each control. Avoid running unsafe community model code; verify weights/licenses and restrict worker filesystem access.

## 7. Data model and UI
SQLite with encrypted sensitive fields once recording implemented: session(id, timestamps, state, policy), transcript_segment(session, channel, time_range, original, translation, model_version), voice_profile(id, consent_record, encrypted_embedding, created_at), model_manifest(id, version, checksum, license), preferences(language, device ID, modes). Session ephemeral by default, configurable retention for saved meetings. No voice embeddings or call contents in logs, crash reports, Git or backups unless explicitly authorized.

Desktop UI: status tray, session start/stop, microphone/source selector, independent incoming/outgoing modes and languages, processing/privacy indicator, floating bilingual captions, health/latency diagnostics, emergency mute/bypass, enrollment, model and history screens. Mobile: same conceptual controls with in-app call UI and native permissions, interruption handling and background behavior per OS policy. Accessibility: keyboard shortcuts and focus, high contrast, captions readable, screen reader labels.

## 8. Performance and acceptance
Initial target on CPU-only 16 GB machine: stable captions P95 <= 1.5 s after stable utterance, translated speech P95 <= 3 s after stable phrase; aspirational <= 1.7 s in optimized profile. No guarantee; measure end-to-end including segmentation, buffering, network (hybrid), synthesis and device output. Track real-time factor, P50/P95/P99 delays, queue drops, CPU/RSS, underruns, WER, translation adequacy, voice similarity with consent, phoneme score accuracy, battery mobile. Establish benchmark hardware and test English accents, bilingual code switching, silence, overlapping speech, numbers, acronyms and disconnects. Use recorded licensed/consented or synthetic fixtures. Compare against original transcript and measure clipping/drift. Release blocked by real device loopback and privacy egress tests.

## 9. Delivery
Protected main (when configured), PR reviews, CI on Linux/macOS/Windows and mobile emulator/device suites, static analysis, sanitizer test, dependency and model license inventory, reproducible signed installers and rollback. Use staged deployment; no automatic capture on login. Docs and integration manual reflect actual supported devices. First milestone is only PCM core, not a working call interpreter.
