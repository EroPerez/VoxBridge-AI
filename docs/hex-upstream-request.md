# Hex upstream: findings and draft feature request

Status of the two limits VoxBridge hit when integrating the Hex local API,
re-checked against the upstream documentation on 2026-12-19
([docs/streams.md](https://github.com/anomalyco/hex/blob/dev/docs/streams.md),
installed Hex on the development host reports `apiVersion: 2`, matching the
adapter's pin).

## Findings

1. **Single live stream: still upstream.** The limits table documents
   "Live streams: 1 (a second create answers `409 stream-busy`)". Live-verified
   against the installed Hex on 2026-12-19 (model `whisper_large_v3_turbo`,
   `partials: false`, `leaseMs: 10000`): a second `POST /streams` while one is
   open answers `409 {"code":"stream-busy"}`; cancel answers `204`.
   VoxBridge's duplex worker serializes the two channels' phrases through one
   stream — matching upstream is correct today; true simultaneous duplex would
   need a limit raise (filed below).
2. **Partial transcripts: no longer a hard limit, but model-dependent.**
   `POST /streams` answers `partials: true` only "when the loaded model can
   stream on its device"; `partial` SSE events (`stable`/`tentative`) exist in
   the protocol. The observed `partialTranscripts=false` reflects the model
   loaded at verification time, not the API. Consuming partials is a potential
   enhancement (live captions), not an unblock — it requires a streaming model
   and an SSE event consumer in `voxbridge/hex_api.py`.
3. **Lease/heartbeat: the adapter is safe by design.** Streams end after 10 s
   without audio or heartbeat. VoxBridge opens one short stream per phrase
   (≤6 s) and pushes audio in 1 s chunks — every push renews the lease, so no
   heartbeat is needed.
4. **Endpoints and error codes match.** The adapter uses exactly the
   documented routes (`/streams`, `/audio`, `/finish`, `/cancel`,
   `/capabilities`), the `X-Hex-Stream-Token` header, and maps the documented
   `model-mismatch`/`stream-busy` codes. New upstream surface (`finish
   ?process=global`, meeting events, active levels) is not used and not needed
   for phrase transcription.

## Feature request — filed as [anomalyco/hex#4213](https://github.com/anomalyco/hex/issues/4213)

Filed 2026-12-19 with owner approval. The filed body extends the draft below
with the live verification sequence (`/capabilities`, `201` create with
`partials: false` and `leaseMs: 10000`, second create `409 stream-busy`,
cancel `204`) against the installed Hex (Linux, apiVersion 2, model
`whisper_large_v3_turbo`). No duplicate existed in the tracker (searched:
"stream-busy", "concurrent streams", "multiple streams", "two streams",
"streams limit", "duplex stream").

> **Title:** Allow more than one concurrent live `/streams` stream (or a
> documented duplex mode)
>
> **Body:**
>
> Apps that do real-time *bidirectional* speech interpretation (e.g. a
> two-party call bridge that transcribes both sides) need one stream per
> audio channel, or a single stream that multiplexes channels. Today
> `docs/streams.md` documents "Live streams: 1", so a second
> `POST /streams` answers `409 stream-busy` and such apps must serialize
> phrases across channels — which adds latency and loses per-channel
> timing.
>
> Requests, in order of preference:
>
> 1. Raise the concurrent-stream limit (even to 2) with the existing
>    scheduling guarantees ("dictation always comes first" unchanged).
> 2. Or document a channel/multiplex field on a single stream so one lease
>    can carry two isolated audio tracks.
> 3. Or confirm the limit is intentional and permanent, so clients can stop
>    treating `stream-busy` as transient.
>
> Context: VoxBridge (local-first speech assistant, MIT) integrates `/streams`
> at apiVersion 2 and serializes its duplex worker around this limit today;
> its error mapping already treats `stream-busy` as "stop the other stream
> and retry". Happy to test any of the options against a real duplex client.

## Follow-ups if upstream changes

- Limit raise → drop the serialization in the duplex worker, one stream per
  channel, keep the fail-closed apiVersion pin.
- Streaming models in the wild → add an SSE consumer for `partial` events
  behind the existing caption path; keep `finish`-only as the default.