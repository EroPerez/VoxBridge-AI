# System default output during listening sessions

While an **Escuchar contenido** (listen) session is active, Studio can
temporarily make VoxBridge the system default output so the computer's audio
flows through the translation pipeline. The feature is session-scoped,
consent-gated and fail-closed: nothing changes without explicit confirmation,
every change is verified, and the previous output is restored on stop or loss
of the session — respecting any output change the user makes in the meantime.

## Guarantees (all platforms)

- The switch only appears for the active session's own virtual output; the
  server re-checks the session state on every request.
- Enabling requires explicit confirmation in the consent dialog (audio of
  *other* applications, including notifications, may be processed).
- Before switching, the previous default is read and both endpoints are
  verified; after switching, the change is confirmed by re-reading it.
- Any failure rolls the change back and surfaces a visible diagnostic.
- Restore happens on demand, on session stop, and on session loss. If the
  default no longer points at VoxBridge (the user picked another output), the
  restore is a no-op.
- The microphone is never touched by this feature.

## Platform adapters

The seam lives in `voxbridge/system_output.py` (`controller()` +
`capability()`), reported to the UI through `/api/info` as `system_output`.

| Platform | Adapter | Status |
|---|---|---|
| Linux | PipeWire-Pulse/PulseAudio via `pactl` | **Supported** (validated flow, contract-tested) |
| Windows | WASAPI default endpoint via `pycaw` | Experimental — pending real-hardware validation (F1-02) |
| macOS | CoreAudio default output device via pyobjc | Experimental — pending an approved virtual endpoint and real-hardware validation (F1-03) |

The Windows and macOS adapters are implemented behind guarded imports and stay
**gated off** in `capability()` until validated: Studio reports them as
unavailable with a reason instead of offering an unverified control. To enable
a platform, validate it on real hardware (switch, confirm, restore, user
override) and add it to `VALIDATED` in `voxbridge/system_output.py`.

Note that listen mode itself is still Linux-only until the platform bridges
support `--listen-only` (F1-02/F1-03); the default-output gate rides on top of
that restriction.

## Dependencies

- Linux: `pactl` from the PipeWire-Pulse or PulseAudio user session.
- Windows: `requirements-windows.txt` (`pycaw`).
- macOS: `requirements-macos.txt` (`pyobjc-framework-CoreAudio`).

Missing dependencies raise `OutputUnavailable` with actionable guidance; they
never degrade silently.