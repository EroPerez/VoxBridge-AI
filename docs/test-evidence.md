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
