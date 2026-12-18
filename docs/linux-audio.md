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

The program creates two session-specific null sinks. In the meeting application, manually select:
- Microphone: the printed microphone monitor source.
- Speaker: the printed call_audio sink.

Do not change the system default speaker or microphone. Only route the intended meeting to the call_audio sink. Do not connect any other stream to it. The bridge captures that sink's monitor, forwards it to the explicitly selected headphones, and separately sends the physical microphone through the C++ PCM core to the microphone monitor. The server negotiates 16 kHz mono native-endian signed PCM. It may internally resample to hardware format.

Stop with Ctrl+C. The program stops the child streams and unloads session-owned modules, checking their identifiers and names before cleanup. If the process is forcibly killed, modules can remain until manual cleanup; list them with pactl list modules short, identify the exact session-specific names, and unload only the intended module IDs. Restore the original device selection in your meeting application. No defaults or persistent system configuration are modified.

## Verification checklist (requires real Linux audio hardware)

1. Check both new virtual device names, explicitly route only a test meeting.
2. With two test participants, verify original speech in both directions and no channel crossover.
3. Test quiet and loud speech, headphones, disconnection, reconnect, simultaneous speech.
4. Confirm failure stops forwarding and no cloud or file recording occurs.
5. Check Ctrl+C removes only the two created modules.
6. Measure end-to-end delay, CPU, clipping and loss; do not infer latencies from requested buffer sizes.
7. Verify route behavior on device changes with both PipeWire-Pulse and PulseAudio.

## Known limitations

No real audio devices or sound server were available to this development environment. The seven Python tests use the real compiled PCM core and simulated server metadata, not live audio. The adapter periodically verifies selected endpoints and stops on a mismatch, but cannot atomically prevent server-side stream relocation in the interval before detection (especially after hotplug). Pulse subprocess buffers also limit deterministic mute latency. A native stream adapter that prevents automatic relocation, robust callbacks, timestamp/drift handling, echo cancellation, and hardware validation remain release gates. The desktop pipeline and Studio implement translation, Hex and optional cloning; no privacy-certified call path or hardware acceptance is claimed.
