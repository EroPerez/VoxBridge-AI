# Roadmap

This table describes acceptance goals. See the [implemented architecture](architecture.md) for current behavior and [backlog](backlog.json) for phase criteria. Stable issue IDs are dependency references, not GitHub issue numbers.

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

Privacy requirements apply to every phase. For mobile implementation and remaining acceptance checks, see [PC pairing](mobile-pairing.md) and [hardware validation](hardware-validation.md).
