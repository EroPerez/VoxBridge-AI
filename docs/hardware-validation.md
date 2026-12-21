# Hardware validation runbooks

Turnkey checklists for the pending hardware gates: Windows (F1-02), macOS
(F1-03), Android (F6-01), iOS (F6-02) and the AEC acoustic tuning (F1-06
caveat). Every gate is implemented in source and unit-tested, but **nothing
below is certified until it is executed on real hardware** and the evidence
block is filled. The installers self-verify since PR #74 (readiness doctor),
so a broken environment fails loudly at step 1 instead of mid-test.

## Evidence template

Copy this block per run and attach outputs (terminal logs, screenshots):

```text
Date / operator:
Machine (model, CPU):            OS + version:
App commit:                      Doctor output (paste):
Results per criterion:  PASS / FAIL + evidence
Anomalies / follow-ups:
```

## Windows duplex — F1-02

Prerequisites: Windows 10/11 x64, Visual Studio Build Tools with the C++
workload and Windows SDK, Python 3.11/3.12, model bundle (or `--models`).

1. Clone the repo, then `.\scripts\install-windows.ps1 -SystemDeps -Models`.
   The installer ends with the readiness doctor: it must print `Ready.`
2. From a **VS Developer PowerShell**: `.\adapters\windows\build.ps1 -Test`.
   Pass criteria: WASAPI exe + DLL compile, PCM-router and core tests run,
   CLI help smoke exits 0.
3. `python adapters\windows\bridge.py devices` — endpoints enumerate.
4. Duplex with four explicit endpoints (mirrors the macOS contract):
   ```powershell
   python adapters\windows\bridge.py start --mic MIC --call-speaker CALL_SPK --send SEND --headphones PHONES --config configs\installed.example.json --my-language es --their-language en --out-mode translate --in-mode translate --confirm-processed-audio --confirm-original-audio --json-events
   ```
   Pass criteria: `ACTIVE`, `VB_EVENT call_routes`, generated speech only on
   processed routes.
5. Acceptance (F1-02): capture of the selected supported endpoint works;
   virtual-endpoint installation is documented **or recorded as absent**
   (the adapter requires existing trusted virtual endpoints — no silent
   fallback); leak tests: unplug/fail a selected device mid-session → session
   ends non-zero with a diagnostic, no raw audio on processed routes; hotplug:
   re-plug and restart succeeds.
6. Echo (optional): calibrate per the AEC section, then `--echo-delay-ms N`.

## macOS CoreAudio — F1-03

Prerequisites: macOS, Python 3.11/3.12, two distinct BlackHole devices
(2ch + 16ch), microphone permission for the terminal.

1. `bash scripts/install-macos.sh --system-deps --virtual-audio --models` →
   doctor must print `Ready.`
2. Grant microphone permission (System Settings → Privacy & Security), then
   `python adapters/macos/bridge.py devices` — four distinct endpoint IDs
   (physical mic, BlackHole capture, BlackHole render, physical headphones).
3. Start exactly as [macos-audio.md](macos-audio.md) step 3 (same four
   endpoints, explicit consent flags).
4. Acceptance (F1-03): system permissions honored (denied mic → session
   refuses, no degradation); the approved virtual endpoint routes correctly
   (call app speaker → BlackHole 2ch, call app mic ← BlackHole 16ch); device
   changes: unplug a BlackHole mid-session → streams abort with a diagnostic,
   no raw fallback; permission denial mid-session ends the session non-zero.
5. Use headphones; never select system-wide playback as input.

## AEC acoustic tuning — F1-06 caveat

Prerequisites: the call's real microphone and headphones/speakers, a quiet
moment (the calibration plays ~1.3 s of audible signal).

1. `.venv/bin/python scripts/calibrate_echo.py --source MIC --sink SPK` →
   note the recommended `--echo-delay-ms N` (±~15 ms) and the echo ratio.
   Exit non-zero means no usable echo: fix device/volume and repeat.
2. Start the session with that value (CLI `--echo-delay-ms N` or Studio's
   echo-delay field; range 0–400 ms).
3. Real call test: the remote party speaks while you stay silent → remote
   hears no echo of themselves; then you speak → remote hears you clean.
   Repeat at 25/50/75% output volume.
4. If echo remains: re-run the calibrator (different room state), compare
   N±15 ms, check the echo ratio (weak echo → move mic closer / raise volume).
5. Record: measured delay, volumes tested, observed behaviour.

## Android in-app call — F6-01

Prerequisites: physical Android device (API 26+), USB debugging on a trusted
device, build machine with Java 17 + Android SDK platform 35 + Gradle 8.9,
and a VoxBridge host reachable over trusted TLS (see
[mobile-app.md](mobile-app.md) "Run on your own desktop").

1. Host: install the signaling package, generate the admin token and room
   (`scripts/create_mobile_room.py`), start `voxbridge.signaling` with a
   certificate trusted by both devices.
2. `gradle -p mobile/android assembleDebug` → install the debug APK via adb.
3. In the app host choose **Llamada VoxBridge** (or open
   `https://host:9443/mobile/call.html`); enter room, role,
   invitation token; grant microphone only for the chosen origin.
4. Acceptance (F6-01): native permissions prompt once per chosen server and
   in-app duplex audio works (two devices, two-party call); background
   interruption: press Home mid-call → the WebView closes, audio stops, no
   recording remains; real-device audio test on the actual handset (latency,
   interruptions, route switching); confirm the app is its own WebRTC client —
   no third-party call injection.
5. Optional private-host inference: authorize both peers, verify phrases
   process on the desktop host and captions appear; overload → call closes
   (no raw fallback).

## iOS in-app call — F6-02

Prerequisites: macOS with Xcode + XcodeGen, physical iPhone (iOS 16+),
development team for signing, host as above.

1. `cd mobile/ios && xcodegen generate && open VoxBridge.xcodeproj` →
   select team + device → run.
2. Acceptance (F6-02): AVAudioSession + WebRTC duplex on the real handset;
   interruption handling (incoming call, Siri, background) stops audio
   cleanly; microphone permission denied → app refuses without degradation;
   confirm no CallKit/private APIs and no universal call capture (the host
   is a WKWebView app).
3. Store signing and App Store submission remain out of scope (open task).