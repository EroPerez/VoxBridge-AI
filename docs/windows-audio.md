# Windows WASAPI duplex bridge — experimental F1-02

Native Windows 10/11 adapter using shared-mode WASAPI, explicit endpoint enumeration and selection and render endpoint loopback. The original PCM audio is forwarded through the portable core; incoming and outgoing PCM are independent. This is a prototype, not a released call interpreter.

## Requirements

Visual Studio 2022 C++ desktop workload and Windows SDK; Windows 10 or 11; physical microphone, headphones, and two independent trusted signed virtual audio routes (render endpoints). No driver is bundled, installed or altered. Use only a compatible, authorized virtual audio device installed by the user. Driver installation, signing, distribution and verification remain separate release work.

- Route A: meeting application speaker -> dedicated virtual render endpoint -> WASAPI loopback capture. No other application's audio should be sent here.
- Route B: VoxBridge output -> different virtual render endpoint -> its paired virtual microphone source selected manually in meeting app.
- Headphones are a third render endpoint, distinct from A and B. Use headphones to limit acoustic feedback.
- Mic: physical capture endpoint, not the paired cable microphone. The adapter verifies endpoint data flow and distinct render IDs, but cannot prove from generic Windows API metadata that an endpoint is physical or an independent cable; the user must verify this.

## Build and use

Run from Visual Studio Developer PowerShell:
```powershell
./adapters/windows/build.ps1 -Test
./build/voxbridge-wasapi.exe devices
./build/voxbridge-wasapi.exe start --mic 'MIC_ENDPOINT_ID' --call-speaker 'VIRTUAL_RENDER_A_ID' --send 'VIRTUAL_RENDER_B_ID' --headphones 'HEADPHONE_ENDPOINT_ID' --confirm-original-audio
```

Use the opaque IDs displayed by the devices command. Do not select defaults, do not connect other applications to route A, and check the meeting app device labels against the virtual route names. The explicit confirmation enables forwarding original microphone audio. No recording, no AI or cloud processing. Notify participants before forwarding or processing call content and do not use this prototype for sensitive calls.

The adapter opens explicit endpoint COM interfaces, negotiates shared-mode signed 16-bit mono 16 kHz PCM and requests sample format conversion from the Windows audio engine. It rejects a negotiated buffer larger than the prototype budget and exits on unsupported formats. Poll interval 5ms and requested buffer 40ms are configuration values, not measured latency. There is no automatic switch to a different device. Ctrl+C stops the client streams; on an error, RAII stops and resets them. Restore original audio devices in your meeting application. No defaults or persistent system settings are modified.

## Release tests requiring Windows hardware
1. Build on Windows with the SDK; CI must pass before use. Enumerate and select distinct intended routes.
2. With two consenting test participants, verify outbound and inbound channels and no digital feedback; verify no other app is included in loopback.
3. Test unplugging devices, disabling capture permissions, virtual endpoint failure, format negotiation, silence, sound gaps, sustained load, and concurrent speech.
4. Verify process stop discards queued audio; measure actual end-to-end delay, render glitches, clock drift and audio quality.
5. Verify the trusted signed driver and paired virtual device behaviour, plus installation/uninstallation with explicit user approval.

## Limitations
This environment has no MSVC or Windows SDK. The WASAPI translation unit is uncompiled here. Only the portable PCM packet assembler, queue and core are compiled and tested on Linux. Windows CI is configured but not run. No virtual-driver signing, native microphone installation, application-level loopback isolation, hardware testing, AEC or ASR/TTS integration. Endpoint loopback may contain any app routed to that endpoint; the dedicated virtual endpoint is required. Polling, format conversion and user-managed endpoint setup are interim choices; later native event-driven audio and hardware tests are release gates. Capture and playback clocks are independent; drift compensation is not implemented. Stop on disconnect/discontinuities and excessive backlog; some queued audio may already have reached the OS/client and cannot be recalled.

## References
- https://learn.microsoft.com/en-us/windows/win32/coreaudio/loopback-recording
- https://learn.microsoft.com/en-us/windows/win32/coreaudio/audclnt-streamflags-xxx-constants
- https://learn.microsoft.com/en-us/windows/win32/api/audioclient/nf-audioclient-iaudioclient-initialize
- https://learn.microsoft.com/en-us/windows/win32/api/mmdeviceapi/nf-mmdeviceapi-immdeviceenumerator-enumaudioendpoints

## AI live interpretation through WASAPI DLL

The PowerShell build also creates build/voxbridge-wasapi.dll. After installing local inference models per docs/user-guide.md, run from repository root:
```powershell
python adapters/windows/bridge.py --mic 'MIC_ENDPOINT_ID' --call-speaker 'VIRTUAL_RENDER_A_ID' --send 'VIRTUAL_RENDER_B_ID' --headphones 'HEADPHONE_ENDPOINT_ID' --config configs/installed.example.json --my-language es --their-language en --out-mode translate --in-mode captions --confirm-processed-audio --confirm-original-audio --show-captions
```
The shared Python worker uses separate native capture and playback queues. Raw outgoing audio is not forwarded in translate/normalize modes. The desktop control panel also exposes the four Windows endpoint fields. Windows build and physical audio are not verified locally: execute build.ps1 -Test and perform the hardware checklist before real calls. Virtual endpoint drivers and AEC remain prerequisites.
