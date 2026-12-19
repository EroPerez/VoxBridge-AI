# Audio backend contract

VoxBridge Studio drives local audio through a **backend adapter**: a small CLI
program (a module in this repository or an external one) that VoxBridge spawns
as a child process. The seam exists so another compatible backend — JACK, an
ASIO/WASAPI variant, a CoreAudio wrapper, a PipeWire-Pulse clone — can replace
or complement the shipped ones without touching Studio.

The active backend is reported by `/api/info` (`backend`) and shown in the
diagnostics chip. Current registrations live in `voxbridge/studio.py`:

| Platform  | Backend          | Adapter                          |
|-----------|------------------|----------------------------------|
| Linux     | `pipewire-pulse` | `adapters/linux/bridge.py`       |
| Linux (opt-in) | `jack`      | `adapters/jack/bridge.py` (phase 1: discovery; session = F1-06 phase 2) |
| macOS     | `coreaudio`      | `adapters/macos/bridge.py`       |
| Windows   | `wasapi`         | native adapter via `voxbridge.windows_devices` |

The Linux JACK backend is opt-in: set `VOXBRIDGE_LINUX_BACKEND=jack` (and
optionally `VOXBRIDGE_JACK_LIB` for a non-default libjack). It maps JACK
output ports (emitting nodes: microphones, application playback) to sources
and input ports (consuming nodes: speakers) to sinks, excludes `voxbridge_*`
virtual clients, and fails closed — no partial JSON — when libjack, the
server, or port introspection is unavailable. Note that some PipeWire libjack
builds resolve no port names at all; the bridge detects that and refuses.

**Session protocol (phase 2)** is implemented and live-verified against
`jackd -d dummy`: the bridge registers mono float ports, activates the client,
connects by port *name* (capture source → capture port; our output port →
headphones sink; meeting-app patching happens after ACTIVE), and moves audio
through the same portable PCM core (`Core.route`) as the Linux bridge, with a
linear resampler across the server rate and 16 kHz and float↔int16 conversion
at the port buffers. The process callback fails the session closed on error or
backlog overflow; SIGINT/SIGTERM stop it cleanly (exit 0). Echo cancellation
(phase 2b) is implemented: `--echo-delay-ms` (0–400 ms, the calibrated
speaker→microphone delay shown in Studio) wires the shared `voxbridge.echo`
`AcousticFilter` into the session — microphone frames are cancelled against
the headphone render reference before the PCM core, and every frame written to
the phone output feeds that reference, exactly like the Linux/Windows/macOS
bridges. It needs SpeexDSP (`libspeexdsp`); a missing library or an
out-of-range delay fails the start closed before any port opens. Measure the
loop delay with `scripts/calibrate_echo.py` instead of guessing it. The live
session tests are opt-in (`VOXBRIDGE_JACK_LIVE_SESSION=1`) because a
passthrough session on a real server would feed back through the speakers.
Two API pitfalls were measured here (Fedora 45, 2026-12-19) and are encoded
in the bridge: (1) `jack_get_ports` returns port *names* — handles come from
`jack_port_by_name`; treating name pointers as handles fails validation, which
initially masqueraded as "the server has no introspection" (an earlier note in
this file and in backlog F1-06 claimed PipeWire's libjack was broken; that was
this adapter's own misuse and is corrected here). (2) A source-built or
distro jackd can resolve `libjackserver` to PipeWire's copy through ldconfig
order, degrading every driver to a "not a master" stub — run such jackd with
its own library directory first on `LD_LIBRARY_PATH`. With both corrected,
live `run_conformance` passes against PipeWire's JACK compatibility on this
host (microphone, application-playback and sink ports enumerated with real
names and flags).

## 1. Discovery contract

Command: `<backend> devices --json-devices` (or `<backend> devices` printing
the same JSON). Must exit `0` and print **one** JSON object on stdout:

```json
{
  "sources": [{"id": "alsa_input.pci-…", "name": "Ryzen HD Audio Controller",
               "default": true, "state": "SUSPENDED", "muted": false, "kind": "audio"}],
  "sinks":   [ …same shape… ]
}
```

Field rules (validated by `tests/test_backend_contract.py`):

- `id`: unique non-empty string; never starts with `voxbridge_` (reserved for
  virtual endpoints) and, for sources, never ends with `.monitor`.
- `name`: human-readable display name. Unnamed endpoints must **never** surface
  as `"(null)"`, `"n/a"` or empty — derive a label (card/port + suffix) or fall
  back to the `id`. (PipeWire reports unset descriptions as the literal string
  `"(null)"`; the Linux adapter translates it.)
- `default`: bool; `muted`: bool; `state`: one of `RUNNING`, `IDLE`, `SUSPENDED`.
- `kind`: `audio` or `bluetooth`.
- Fail closed: any discovery problem exits non-zero with a human message on
  stderr and prints **no** partial JSON.

## 2. Session contract

`<backend> start --config … --mic … --headphones …` with the explicit consent
flags Studio passes (processed-audio confirmation, original-audio opt-in,
echo delay). Requirements:

- **No implicit egress and no recording.** Capture starts only with the
  explicit consent arguments; meeting history is a separate, opt-in, encrypted
  path (`voxbridge/history.py`).
- stdout is the diagnostic channel: plain log lines plus `VB_EVENT {json}`
  lines for captions/metrics/cancellation. Studio classifies known lines and
  ignores unknown ones (never crashes on them).
- Exit codes: `0` clean finish; non-zero means capture is **off** and the
  session ends in an error state with a diagnostic event.
- A backend must die or exit if its capture children die; Studio additionally
  enforces a 30 s watchdog from the client heartbeat.
- Device names passed back to `--mic`/`--headphones` must be validated against
  the discovery listing; ambiguous, virtual (`voxbridge_*`) or monitor entries
  are rejected.

## 3. Invariants (all backends)

- Loopback-only control plane; tokens, CSP and host checks stay in Studio.
- Virtual endpoints use the `voxbridge_` prefix and are excluded from
  discovery listings.
- Runtime directories (sockets, spools) must be private and user-owned; the
  Linux adapter enforces this and refuses fallbacks to remote servers.
- Bounded buffers and deadlines; stale phrases are canceled visibly, never
  replayed silently.

## 4. Conformance

`tests/test_backend_contract.py` exposes `run_conformance(discovery_cmd)` and
`assert_device_schema(devices)`. A new backend conforms when:

```python
from tests.test_backend_contract import run_conformance
run_conformance(["/path/to/your-backend"])   # discovery + schema + invariants
```

The shipped Linux adapter runs the same suite in CI. Session-protocol
behaviour is covered by `tests/test_linux_bridge.py` and
`tests/test_live_streaming.py`; mirror those expectations for a new backend.

## 5. Registering a backend

1. Implement the CLI above (or a module exposing the same surface).
2. Add an entry to `BACKENDS` in `voxbridge/studio.py` and map it in
   `list_devices()` / `build_command()` beside the existing adapters.
3. Run the conformance suite; add any backend-specific tests.
4. Document the backend in this file's table.