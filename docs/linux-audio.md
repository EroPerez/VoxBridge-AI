# Linux duplex bridge — experimental F1-01

This implementation uses the local PipeWire PulseAudio compatibility server (or local PulseAudio). It does not depend on direct libpipewire headers. It supports original and processed audio routes, but real device validation is still required.

## Requirements

Linux user session with PipeWire-Pulse or PulseAudio, pactl, parec, pacat, Python 3, GNU Make, C++17 compiler. The user-owned Unix socket must be in the private XDG_RUNTIME_DIR, defaulting to /run/user/<uid>/pulse/native. Remote servers are unsupported. No sudo needed. Headphones are strongly recommended; optional native SpeexDSP AEC is available with calibrated --echo-delay-ms.

## Build and start

```bash
make shared linux-adapter-test
python3 adapters/linux/bridge.py devices
python3 adapters/linux/bridge.py start --mic YOUR_MIC_SOURCE --headphones YOUR_HEADPHONE_SINK --confirm-original-audio
```

The start flag explicitly authorizes forwarding your original microphone signal, without translation or recording. Inform the other participants before using the bridge. Do not use this prototype for sensitive calls.

In Studio, select both physical endpoints, choose **Translate and synthesize**
in both directions, and start a session. The signal meters show input peaks
(not successful transcription). Speak, pause briefly, and look for the
original and translated sentence in the transcription panel. If the remote
meter stays silent, check the call application's audio routing. The session
panel displays the exact virtual endpoint names, including the microphone and speaker endpoints. Bluetooth sources with colon-separated addresses are supported.
If you choose original audio or captions, explicitly enable original-audio
routing permission; it is not granted automatically.

The program creates session-specific virtual devices. The meeting microphone is a null **sink** that the bridge writes the interpreted speech into, exposed to meeting apps as a **remapped source** (`module-remap-source` mirroring the sink's monitor). PipeWire silently refuses a sink monitor as the system default source, which is why the microphone is a real remapped source rather than a monitor. In the meeting application, manually select:
- Microphone: the printed `voxbridge_*_microphone` source.
- Speaker: the printed call_audio sink.

You may let VoxBridge take the system defaults for this session (the remapped source can serve as the default microphone), or only route the intended meeting app to the call_audio sink; do not connect any other stream to it. The bridge captures the call_audio sink's monitor, forwards it to the explicitly selected headphones, and separately writes the interpreted physical microphone through the C++ PCM core into the microphone sink. The server negotiates 16 kHz mono native-endian signed PCM. It may internally resample to hardware format.

Stop with Ctrl+C. The program stops the child streams and unloads session-owned modules, checking their identifiers and names before cleanup. If the process is forcibly killed, modules can remain until manual cleanup; list them with pactl list modules short, identify the exact session-specific names, and unload only the intended module IDs. Restore the original device selection in your meeting application. No defaults or persistent system configuration are modified.

## Verification checklist (requires real Linux audio hardware)

1. Check both new virtual device names, explicitly route only a test meeting.
2. With two test participants, verify original speech in both directions and no channel crossover.
3. Test quiet and loud speech, headphones, disconnection, reconnect, simultaneous speech.
4. Confirm failure stops forwarding and no cloud or file recording occurs.
5. Check Ctrl+C removes only the modules the session created (three in a call session).
6. Measure end-to-end delay, CPU, clipping and loss; do not infer latencies from requested buffer sizes.
7. Verify route behavior on device changes with both PipeWire-Pulse and PulseAudio.

## Known limitations

The temporary system-default-output feature is documented cross-platform in
`docs/system-output.md` (Linux supported; Windows/macOS adapters implemented
but gated pending real-hardware validation).

No real audio devices or sound server were available to this development environment. The seven Python tests use the real compiled PCM core and simulated server metadata, not live audio. The adapter periodically verifies selected endpoints and stops on a mismatch, but cannot atomically prevent server-side stream relocation in the interval before detection (especially after hotplug). Pulse subprocess buffers also limit deterministic mute latency. A native stream adapter that prevents automatic relocation, robust callbacks, timestamp/drift handling, echo cancellation, and hardware validation remain release gates. The desktop pipeline and Studio implement translation, Hex and optional cloning; no privacy-certified call path or hardware acceptance is claimed.


## Listen to YouTube, a browser or local media

1. In Studio select **Escuchar contenido**. Choose the content language and
   the language you want to hear, plus a physical output.
2. Select **Traducir y sintetizar** for generated translated speech, or
   **Original + subtítulos** to hear the media unchanged with translated text
   (explicit original-audio permission required).
3. Start the session. No physical microphone or outgoing call sink is opened.
4. Start playback and, in your desktop's per-application audio mixer (e.g.
   pavucontrol, Playback tab), choose the displayed session-specific
   `voxbridge_…_call_audio` output for the player/browser stream only.
5. Hear the translated phrases through your physical output and view
   the subtitles. Stop the session and restore the player's previous output.

Alternatively, in **Control de sesión → Audio multimedia**, click
**Salida predeterminada del sistema** and confirm. This routes apps following
the Linux default (including notifications) through the active profile,
including authorized cloud processing. Apps pinned to another output may
need a manual change in the mixer. Restart playback for existing streams.
The microphone stays off. Turn the switch off or stop the session. Expand **Identificadores técnicos** to copy the virtual device name.
Studio attempts to restore the previous output only while the session sink
is still the default. If the device disconnects or Studio crashes, check the
output in Linux Sound settings. This option is unavailable during calls.

VoxBridge does not download
media from websites. Speech recognition can be less accurate for sung
lyrics or audio mixed with music; translation mode emits synthesized
speech rather than a remixed song. Only English and Spanish are supported
by the installed local translation bundle. This dedicated mode is Linux-only.


### Device relocation errors

If Studio reports that a route disappeared or moved, the session stopped
intentionally to avoid sending/capturing audio through an unintended device.
The error identifies the named route and expected/actual endpoint indices.
The adapter requests PipeWire's no-reconnect, no-fallback and no-move
properties on its own streams, and still validates endpoints during playback.
These properties depend on the session manager; no automatic reconnect or
global audio routing changes are made. Reconnect the desired headset, detect
devices and explicitly start a new session. Old virtual modules are removed
only when the exact generated sink name and module ownership can be verified.

## Route churn and module hygiene

Two failure modes measured on PipeWire-Pulse were fixed together:

- **Transient route churn no longer kills sessions instantly.** Call apps
  reconfigure audio for a moment (device switches, room joins), and a virtual
  node can blink out of the graph. `validate_routes` now records a miss and
  announces it once on stderr (*"Audio route X …; retrying for 3 s"*), giving
  the node a bounded 3-second grace to return. Only a route that stays lost
  past the grace fails closed with the original message, so the session never
  dies on a transient blip and never runs degraded silently.
- **Virtual modules no longer leak on shutdown.** PipeWire-Pulse's module
  JSON carries no `index` key, so the ownership check that gated
  `unload-module` could never match and every session left its
  `module-null-sink` modules behind. Cleanup now takes indices from the short
  listing (`pactl list short modules`) and matches ownership by the unique
  generated `sink_name` argument, falling back to the sink's `owner_module`
  when a server echoes an empty argument. Sessions that are hard-killed can
  still orphan modules; those are swept by hand, never silently.
- **The virtual microphone is a real source.** PipeWire-Pulse silently
  refuses a null-sink monitor as the system default source, so the
  "default microphone" toggle could never take effect (the change is
  accepted and then ignored). The session now loads a
  `module-remap-source` that mirrors the microphone sink's monitor;
  meeting apps capture that real source and it can become the system
  default microphone. Verified on PipeWire 1.6.12: monitors are
  rejected, remapped sources are accepted, and audio written to the
  sink flows through the remap source in real time.

### Bluetooth profile switches and stream reconnect

A headset used as both microphone and speaker (the common TWS case) cannot
hold the A2DP and HFP profiles at once. When the microphone stream opens — or
a call app grabs the mic — the session manager destroys the old endpoint node
and rebuilds it under the other profile, killing every stream attached to the
old node (*"Entity killed"*). The device **name** is stable across the switch,
so the adapter now treats a killed stream as recoverable: it announces the
event once on stderr, waits (bounded 5 s grace) for the endpoint to reappear,
re-spawns the stream against the same explicit device and re-validates its
route against the new node index. Each stream may reconnect up to 3 times per
session; past that, or when the endpoint never returns, the session fails
closed with an actionable message pointing at the headset profile. Privacy
invariants are unchanged: streams stay pinned to the user-selected device with
no-reconnect/no-fallback/no-move, and re-spawn uses the same explicit name.
