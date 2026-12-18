# Roadmap

Each phase has acceptance criteria in backlog.json. Stable issue IDs are dependency references, not GitHub issue numbers.

| Phase | Deliverable | Exit gate |
|---|---|---|
| F0 | Foundation and core PCM bridge | Compiled tested audio queue and channel routing |
| F1 | Desktop audio bridge | Real device duplex and mute/bypass validated on Linux, Windows, macOS |
| F2 | Speech intelligence + Hex | Independent ASR streams, partial/final captions and local Hex capability verified |
| F3 | Translation and TTS | EN/ES bidirectional phrase playback with measured latency and semantic tests |
| F4 | Pronunciation + voice identity | Consent-gated profile, cross-language TTS and distinct pronunciation assessment |
| F5 | Privacy + meeting interface | Egress blocked in offline, encrypted optional history, explicit hybrid settings |
| F6 | Mobile | Android/iOS in-app VoIP, system permission and lifecycle tests |
| F7 | Release | Platform CI, signed delivery, accessibility, latency and privacy acceptance |

Privacy requirements apply from F0; F5 verifies and completes protections rather than deferring them. Hardware capture follows F0. Mobile architecture is planned from F0, implementation after desktop core stability. No deadlines promised before benchmark.
