# Bootstrap test evidence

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
