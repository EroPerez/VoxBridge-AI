# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Primary: live interpreters — people running real-time multilingual calls and meetings (Teams, Meet, Zoom, browser content) where VoxBridge listens, translates and captions each phrase while the conversation continues. Secondary (confirmed surface, not primary): language learners using pronunciation practice and content-listening modes.

## Product Purpose

Local-first bidirectional speech interpretation for live conversation: speech recognition, EN↔ES translation, synthesized playback and bilingual captions, plus pronunciation practice and an opt-in encrypted meeting history. Success means a trustworthy live session: every phrase is recognized, translated and captioned without drops, stale audio or silent failures, on ordinary CPU-only hardware.

## Positioning

Your machine interprets the call. Audio and transcripts stay local by construction: no automatic recording, no implicit cloud fallback, opt-in encrypted history with retention, fail-closed limits instead of silent degradation. A cloud conferencing AI cannot truthfully copy this privacy mechanism.

## Operating Context

- Desktop (Linux, Windows, macOS): loopback-only Studio control panel; virtual audio endpoints selected per device in the meeting app; headphones expected (echo).
- Mobile: WebView host clients connecting to a personal HTTPS server; no background capture.
- Live workflows: bidirectional call interpretation and content-listening mode; phrase-by-phrase captions with measured stage latency.
- Privacy workflows: strict network-namespace isolation (Linux), opt-in encrypted meeting history, read-only MCP transcript access.

## Capabilities and Constraints

- Languages: EN and ES only; other languages gated by model availability.
- Live engine: consecutive phrase interpretation (bounded segments, ~6 s max), not word-level simultaneous translation.
- Fail-closed philosophy: bounded queues and deadlines; stale phrases are canceled mid-synthesis with a visible diagnostic; queue overflows stop the session; provider errors never carry audio.
- No automatic model downloads; explicit install with hash-verified integrity and license provenance.
- Explicit consent gates: audio capture, original-audio routing, cloud processing, meeting recording.
- Themes: dark, light and system preference, persisted.
- UI copy is Spanish today; confirmed product direction is bilingual es/en (copy mirrors the user's language) — implementation pending.
- Latency targets (architecture doc): captions P95 ≤ 1.5 s after a stable utterance; translated speech P95 ≤ 3 s after a stable phrase, on a CPU-only 16 GB machine.

## Brand Commitments

- Name: VoxBridge AI; Studio is the desktop control panel.
- Voice: privacy-first and plain-spoken ("Privacidad primero", "Sin grabación automática"); copy currently Spanish.
- No fabricated testimonials, pricing, benchmarks or deployment claims.

## Evidence on Hand

- docs/user-guide.md, docs/architecture.md, docs/roadmap.md, docs/backlog.json (product truth and targets).
- docs/test-evidence.md (real executed runs: synthesis, crypto roundtrips, real Secret Service vault acceptance, real Hex API v2 probes).
- tests/test_ui_accessibility.py and Studio HTTP security contracts (accessibility and loopback auth evidence).
- Rendered Studio screenshots captured this session (dark and light themes).
- Absent: no Figma/design files, no testimonials, no pricing, no marketing site.

## Product Principles

1. Trust over speed in live sessions: never replay stale or partial audio; cancel visibly instead of degrading silently.
2. Privacy by construction: local by default; anything leaving the machine is explicit, consented and encrypted.
3. Visible state: recording, capture consent, cancellation and limits are always observable to the user.
4. Bounded and diagnosable: every queue, deadline and provider has a measured limit and a diagnostic trail.
5. Bilingual reach: the interface must serve es and en users without losing product truth.

## Accessibility & Inclusion

- Established: accessible names for all controls (static contracts), `aria-pressed`/`role` state on the theme switch, `aria-live` transcript region, visible focus rings, keyboard-operable loopback UI.
- Required standard: WCAG-oriented contrast and text sizing to be verified by audit; headphones guidance for echo safety; no color-only status signaling.