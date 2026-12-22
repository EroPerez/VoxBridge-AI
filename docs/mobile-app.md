# VoxBridge Mobile — calls, listening and PC pairing

The mobile client implements its own two-party WebRTC audio calls with a
responsive Spanish interface and Android/iOS application hosts using their
platform WebViews. It is not a third-party call interceptor. The hosts use
WebRTC/Web Audio provided by the system WebView, not a direct native WebRTC
SDK. Browser/media and native device acceptance are still required.

The shared Android/iOS web client uses a responsive navy/blue interface:
room setup, language swapping, independent input/output modes, explicit
permissions, and a separate in-call view with a timer, actual connection and
private engine status, distinct bilingual captions, and mute/end controls.
The sound-wave symbol is branding, not a simulated audio-level meter.
The design follows the blue reference concept: full-width wave, compact stacked
room credentials, side-by-side language/route cards, a luminous 146px call mark,
and bottom-aligned call controls. Native Android and iOS hosts use the matching
navy background and blue action colors. Permission controls remain visible
before joining, unlike the concept; system font metrics and safe areas vary.
Run `python scripts/mobile_browser_smoke.py --screenshots /tmp/voxbridge-mobile-ui`
to generate actual UI screenshots at 320, 390 and 430 CSS pixels. The GitHub
mobile workflow collects these screenshots as an artifact; call captures contain
synthetic test content only. Compare these with the concept before calling the
implementation pixel-perfect.
No sample transcript is shown inside a real call.

## Mobile home and server settings

The Android and iOS launchers open on the home screen without network or
microphone access. The browser client has the same home: opening
https://your-host:9443/mobile/ lists the four modes (**Llamada VoxBridge**,
**Asistir a una reunión**, **Escuchar y traducir**, **Mi PC**) with the same
navy launcher design, plus a **Configuración del servidor** card that shows
the current address, copies it and offers the public certificate when the
server uses the local authority. Nothing is stored on the phone. Choose
**Configuración** in the native hosts to save a trusted HTTPS origin
in application preferences. Saving does not test connectivity. If the first
load fails — an untrusted local CA certificate, a stopped server or a wrong
address — the host replaces the WebView with a clear error card ("Certificado
no confiado" or "No se pudo conectar") that explains the cause and offers
**Reintentar** and **Volver al inicio**; with an untrusted certificate it also
offers **Descargar certificado**, which opens the server's /ca.crt in the
phone browser instead of asking the user to type the address; the dark
background is never left silent. **Olvidar servidor** removes the saved
address. Room IDs and peer tokens do not belong in this field.

- **Mi PC** connects to Studio with a one-use invitation. Both launchers
  normalize the exact /mobile/ path to the HTTPS origin. See the
  [pairing guide](mobile-pairing.md) for captions, voice profiles and
  meeting output on Linux, Windows and macOS.
- **Llamada VoxBridge** opens the room form on the displayed server. On
  first use, **Guardar y conectar** sets the address and opens that form.
- **Asistir a una reunión** opens the live bilingual transcript for a
  meeting in the room or playing through a second device's speaker.
- **Escuchar y traducir** opens personal listening with optional spoken
  translation. Use headphones to prevent feedback. In browsers supporting
  display capture, choose a tab and share its audio. The video track is
  immediately stopped. Embedded mobile browsers generally offer only the mic.
  Neither option intercepts a call in another mobile app.

### Personal listening

Start the HTTPS server below with --inference-config and issue a separate
private pass from the host. The server and app must both be updated.

```sh
python scripts/create_mobile_room.py --listener --server https://your-host:9443 \
    --admin-token-file signaling-admin.token --output-dir personal-listening
```

Paste the contents of personal-listening/listener.txt into the selected
mobile mode or /mobile/listen.html. Each pass is reusable until expiry
(20 minutes from issue) or administrator revocation via DELETE /rooms/{id}.
Keep it private and delete the file after use. A listening pass cannot join
a call or process call audio from a WebRTC room. A call invitation cannot
be used as a listening pass. Obtain permission from everyone before starting.
Speech phrases go to the configured personal server. Stop ends capture and
cancels client requests but an already submitted phrase can finish processing.
Up to 40 entries stay in the page until cleared, a new session starts, or
the page is hidden. No automatic cloud fallback or background recording.

Device acceptance: launch offline, cancel setup, reject HTTP and credentials,
save a valid HTTPS origin without connecting, restart and verify the address,
open the call form, exit, forget the address and verify setup returns. Confirm
the microphone starts only after consent and pass validation. Check stop, background, denied permission and an expired pass.

## Privacy and processing modes

Raw WebRTC audio is sent peer-to-peer, with no central media relay. By
default there is no external STUN/TURN server, so direct connection is
normally tested on the same local network. For other networks the host
administrator can explicitly configure trusted STUN/TURN services, which
may expose networking metadata or relay encrypted media.

The optional private inference mode processes speech on **your personal
VoxBridge desktop/server**, not on the mobile handset. It never uses a hybrid
cloud profile and does not persist requests or audio. Both peers must
affirmatively authorize sending phrases of their call to this host, over
HTTPS; the host administrator must be trusted. This is not a claim of
end-to-end privacy against the inference host. On-device mobile models
remain open; without the host the app supports original audio and mute only.

Each peer can independently select outgoing and incoming original,
captions, translation, normalization, or mute. For outgoing
translate/normalize/mute, only a Web Audio MediaStreamDestination track is
attached to the peer connection, never the original microphone track.
Incoming translate/normalize plays synthesized PCM only; original/captions
are explicitly selected alternatives. The worklet compacts 16 kHz PCM and
detects bounded phrases, the local host runs the existing ASR/translation/TTS
chain in an isolated inference process, and results are returned in memory.
No raw fallback on overload or inference error; the client closes the call.
This is consecutive phrase interpretation, not word-by-word simultaneous
translation. Use headphones and choose the language actually heard from
the other peer (if their output is already translated, select that language).

## Run on your own desktop

Install the model bundle according to the desktop user guide and the
optional signaling package:

```sh
pip install --require-hashes -r locks/signaling.txt
umask 077
python -c 'import secrets; print(secrets.token_urlsafe(48))' > signaling-admin.token
python -m voxbridge.signaling --bind 0.0.0.0 --port 9443 \
    --admin-token-file signaling-admin.token \
    --tls-cert /path/to/trusted-certificate.pem --tls-key /path/to/private-key.pem \
    --inference-config configs/installed.example.json
```

Omit --inference-config for original-only peer calls. Use a valid TLS
certificate for the selected hostname, trusted by both devices; never
disable certificate verification. Keep the host on a private network
unless you have reviewed its network exposure. The server requires TLS
when bound to non-loopback interfaces. Use the same HTTPS origin on both
phones. Generate one room and two private invitation files:

The same server can be started and stopped from **Studio → Configuración →
Servidor local** (port, optional local inference profile, and explicit consent
for non-loopback binding). For non-loopback binding Studio generates or reuses
a private local CA (`certs/`) and signs a leaf for the chosen IPv4 — the
private key never leaves the machine — and serves the public CA at `/ca.crt`
for transfer after independent verification. The Android app trusts system roots only.
For a verified local CA use a browser that trusts it. The CLI accepts your own TLS files. Studio generates the
owner-only admin token, shows the mobile URL, surfaces startup errors and
deletes the token when the server stops. The CLI flow below remains equivalent:

```sh
python scripts/create_mobile_room.py --server https://your-host:9443 \
    --admin-token-file signaling-admin.token --output-dir mobile-invitations
```

Share caller.json with the caller and callee.json with the callee by a
trusted channel. Do not share the admin token. Open
https://your-host:9443/mobile/ on each phone or use an app host, choose
**Llamada VoxBridge** and enter the room ID, role and corresponding token,
choose audio modes, grant the microphone and (if needed) both enable the
private-processing consent.
Room lifetime is 20 minutes including setup; no reconnect and no hidden
recording. Leaving the room invalidates both credentials.

## Optional ICE configuration

Supply --ice-config /path/to/ice-private.json to use explicit ICE servers
(the same configuration is sent only to authenticated room participants).
For example, use the JSON array of RTCIceServer objects containing
`urls` and, for TURN, `username` and `credential`. Prefer short-lived
TURN credentials and never commit the file. Default: empty array, no
third-party ICE discovery.

## Native app hosts — build instructions

### Android (API 26+, compile SDK 35)

Install Java 17, Android SDK platform 35, build tools and Gradle 8.9.
From the repository root:

```sh
gradle -p mobile/android assembleDebug
```

The debug APK is written under mobile/android/app/build/outputs/apk/debug/.
Install using adb on a trusted device. The host allows HTTPS only, denies
camera permissions and cross-origin navigation, requests the microphone
only for the chosen server, and closes the WebView on background/exit.
Android debug builds are not release-signed.

### iOS (iOS 16+)

On macOS, install Xcode and XcodeGen, then:

```sh
cd mobile/ios
xcodegen generate
open VoxBridge.xcodeproj
```

Select your development team and device in Xcode. The WKWebView keeps
website data nonpersistent, prompts only for the chosen HTTPS origin's
microphone, rejects other origins, stops on background and audio-session
interruption. No private APIs, CallKit interception, signing identity or
App Store submission is included.

## Validation

- Local Python tests: real HTTP/WebSocket auth, bilateral consent, request
  limits, local pipeline contract, no arbitrary signaling relay, real Flite
  PCM returned over the authenticated endpoint with synthetic ASR/translation.
- Node tests: actual resampling, PCM framing, segmentation, encode/decode
  and route isolation decisions.
- CI: two Chromium peers with synthetic microphones and actual Flite TTS;
  Android Gradle debug build and unsigned iOS Simulator build. These builds
  and media tests require platform tooling unavailable in the current
  execution environment; actual device acceptance remains open.
- Real ASR/translation/voice clone weights, real microphone permissions,
  audio interruption and route switching, hardware latency, NAT/TURN,
  handset-local inference, store signing and accessibility acceptance remain
  required before production deployment.

Reference API documentation:
https://developer.mozilla.org/en-US/docs/Web/API/RTCPeerConnection
https://developer.apple.com/documentation/webkit/wkuidelegate

### Optional end-to-end check with installed models

With the local English/Spanish bundle, Playwright Chromium, model dependencies
and aiohttp installed, run the following from the repository root.

```sh
python scripts/mobile_models_smoke.py --screenshots /tmp/voxbridge-model-check
```

This creates a temporary loopback server and a listener pass through the CLI,
feeds speech synthesized by Piper to Chromium's test microphone, and checks
the bilingual output with the real local models in both directions. It does
not use your microphone or exercise physical audio routing.

## Phone as the translated microphone for a Linux meeting

Use the phone for your own speech and the Linux computer for the actual
meeting. This is a virtual audio input, independent of meeting-provider
accounts or APIs. It does not tap an Android/iOS call or translate incoming
meeting audio. Use headphones on the PC and inform all participants.

1. Install the local model bundle and signaling dependencies above. The
   computer needs the repository checkout, PulseAudio or PipeWire-Pulse with
   module-null-sink and module-remap-source, pactl, parec and pacat. Run as
   your desktop user. Start signaling as above with the additional flag
   `--meeting-mic`. The virtual input is disabled unless you opt in.
2. On the host, create a private pass for your phone.

```sh
python scripts/create_mobile_room.py --meeting-mic --server https://your-host:9443 \
    --admin-token-file signaling-admin.token --output-dir my-microphone
```

3. Keep my-microphone/mic.txt private. Anyone holding the pass can send
   translated speech to the computer's virtual microphone for 20 minutes
   from issue. Only one connection is accepted at a time. Delete the file
   after transferring it securely. To revoke the pass use the authenticated
   DELETE /rooms/{id} endpoint with the part before the dot as the ID.
4. On the phone choose **Asistir a una reunión** → **Hablar en una reunión
   del PC**. Choose the meeting app for routing instructions, paste the pass,
   choose the direction, confirm consent and activate the microphone.
5. On the PC select **VoxBridge_Translated** as input for the meeting. In
   Google Meet or Zoom check Audio settings, or in Teams check Devices.
   Keep the output on your headphones. Verify with the input meter before
   unmuting. Any local app using this source can hear the synthesized speech.
6. Stop transmission on the phone to disconnect. Mute the meeting before
   stopping the signaling server or switching devices. Meeting apps may
   switch back to a physical microphone when the virtual device disappears.

The phone sends bounded speech phrases over the authenticated WebSocket.
Only local synthesis output is written to the virtual device. Phrases are
serialized and overload stops transmission. No automatic raw-audio fallback.
