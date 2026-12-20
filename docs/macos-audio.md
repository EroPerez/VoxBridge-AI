# macOS: explicit CoreAudio routing

This adapter is source-complete but has not been run on Mac hardware. It uses
PortAudio via sounddevice, not ScreenCaptureKit or phone-call interception.
Use two different virtual loopback devices (for example BlackHole 2ch and
16ch), not a single cable or a multi-output device that mirrors raw voice.

1. Install Python 3.11/3.12, FFmpeg and the local model bundle. Install the
   optional macOS audio lock (`pip install --require-hashes -r locks/macos.txt`). Obtain BlackHole from
   https://github.com/ExistentialAudio/BlackHole and follow its installer.
2. Grant microphone permission to your terminal or Python application in
   macOS Privacy & Security. Configure independent virtual endpoints in Audio
   MIDI Setup. Use headphones. Do not select system-wide playback as input.
3. List endpoint IDs with `python adapters/macos/bridge.py devices`.
   In your call app, set speaker to the first cable and microphone to the
   second cable. In Studio, select your physical microphone, first cable
   capture endpoint, second cable render endpoint, and physical headphones.
   Four distinct endpoint IDs are required.
4. Start with `python -m voxbridge.studio`, or:
   ```sh
   python adapters/macos/bridge.py start --mic 1 --call-speaker 2 --send 3 --headphones 4 --config configs/installed.example.json --my-language es --their-language en --out-mode translate --in-mode captions --confirm-processed-audio --confirm-original-audio --show-captions
   ```
   Replace example IDs with current IDs. The adapter explicitly checks 16 kHz
   mono PCM support; incompatible devices are rejected instead of silently
   changing routing. The implementation uses bounded buffers and aborts
   streams on loss, overflow or underflow, rather than forwarding raw audio
   on processed routes.

Before use in a real meeting, verify only intended audio reaches each
endpoint, unplug each device, test long calls and latency, and restore the
call app's original devices when done. No hardware evidence is available
yet; CoreAudio support is not certified. A system-wide virtual driver is not
bundled. For raw stream behavior see
https://python-sounddevice.readthedocs.io/en/latest/api/raw-streams.html.
