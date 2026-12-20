# VoxBridge AI

**Habla con naturalidad, sin barreras de idioma.**
Intérprete de voz bidireccional y local-primero para escritorio y móvil, integrado de forma independiente con [Hex](https://github.com/anomalyco/hex).

**Speak naturally, without language barriers.**
Local-first, bidirectional speech interpretation for desktop and mobile, independently integrated with [Hex](https://github.com/anomalyco/hex).

---

## Capturas / Screenshots

| Escritorio (VoxBridge Studio) | Móvil (llamada WebRTC) |
|---|---|
| ![Studio en vivo](docs/screenshots/studio-live.png) | ![Configuración móvil](docs/screenshots/mobile-setup.png) |
| ![Model Studio: clonación de voz](docs/screenshots/studio-clone.png) | ![Llamada móvil con subtítulos](docs/screenshots/mobile-call.png) |

Capturas reales de la aplicación (interfaz en español; en la llamada móvil el audio de prueba es sintético).

---

## Arquitectura / Architecture

<!-- Espacio para el diagrama: edita el bloque mermaid de abajo; GitHub lo renderiza. -->
<!-- Architecture space: edit the mermaid block below; GitHub renders it. -->

```mermaid
flowchart TD
  MIC[🎤 Micrófono / Microphone] --> AD[Adaptador de audio de plataforma<br/>PipeWire · WASAPI · CoreAudio]
  CALL[📞 Audio de la llamada / Call audio] --> AD
  AD --> VAD[VAD + ASR local<br/>Whisper · Hex]
  VAD --> SUB[Subtítulos bilingües<br/>ES ⇄ EN]
  VAD --> TR[Traducción<br/>OPUS-MT]
  TR --> TTS[Síntesis de voz<br/>Piper · XTTS clonada]
  SUB --> UI[VoxBridge Studio · Móvil / Mobile]
  TTS --> OUT[🎧 Salida / Output<br/>auriculares · micrófono virtual · VoIP]
  CL[🔐 Clonación de voz con consentimiento / Consented voice cloning<br/>XTTS local] --> TTS
  HI[📜 Historial cifrado opcional / Optional encrypted history] --- UI
```

---

## Español

### ¿Qué es VoxBridge?

VoxBridge escucha tu micrófono y el audio de la otra persona, transcribe
frases y las traduce entre **español e inglés** en tiempo casi real, y lee la
traducción en voz alta con una voz sintética. Con tu consentimiento explícito
puede usar **tu propia voz clonada** (XTTS local) como voz de salida.

- **Escritorio:** *VoxBridge Studio* es una interfaz local (solo loopback) que
  controla el pipeline real: dispositivos de audio, rutas, subtítulos
  bilingües en streaming, práctica de pronunciación, procesamiento de archivos
  de audio, Model Studio (modelos locales y clonación de voz), integración con
  Hex e historial de reuniones cifrado y opcional.
- **Móvil:** una app web responsiva con hosts Android/iOS hace **llamadas
  WebRTC entre dos teléfonos** con subtítulos y traducción. Puede procesar el
  audio en **tu propio escritorio** (modo privado) o solo enviar audio original.
- **Privacidad primero:** el audio **nunca se graba** de forma automática; toda
  captura requiere activación explícita; no hay nube obligatoria (la
  inferencia en la nube es opcional y visible); el historial es opt-in y
  cifrado localmente.

### ¿Qué incluye?

- **CLI y núcleo de audio C++17** probado y sin dependencias externas.
- **Studio** (interfaz web local) con más de 300 pruebas automatizadas.
- **Modelos locales:** Whisper (reconocimiento), OPUS-MT (traducción),
  Piper (voz), Flite (inglés integrado) y XTTS (clonación, opcional).
- **Hex:** integración independiente como motor local de transcripción.
- **Instaladores** para Linux, macOS y Windows, y pipeline de releases
  binarias multiplataforma.

### Instalación

Requiere **CPython 3.12** (3.11 también; 3.13+ no cualificado).

```sh
# Linux
bash scripts/install-linux.sh --system-deps --models
./VoxBridge.sh

# macOS (Homebrew y Xcode CLT)
bash scripts/install-macos.sh --system-deps --virtual-audio --models
./VoxBridge.sh
```

```powershell
# Windows
.\scripts\install-windows.ps1 -SystemDeps -Models
.\VoxBridge.cmd
```

Opciones adicionales del instalador: `--clone` (motor de clonación XTTS),
`--voice-vault`, `--cloud`, `--signaling` (servidor de llamadas móviles).
La guía completa está en [docs/install-desktop.md](docs/install-desktop.md).

### Estado actual (honesto, 0.2.0)

- ✅ **Linux:** verificado con hardware real, incluida recuperación Bluetooth
  y rutas de audio PipeWire/Pulse.
- ⚠️ **Windows/macOS:** adaptadores implementados; compilación y verificación
  en hardware físico pendientes.
- ⚠️ **Móvil:** cliente y hosts Android/iOS implementados; validación en
  dispositivos físicos y tiendas pendientes.
- ⚠️ **Clonación XTTS:** funciona en local; la latencia en CPU para llamadas
  en vivo no está medida.
- El núcleo de audio nativo está probado con PCM generado; las rutas de
  captura siempre exigen activación explícita.

### Documentación

[Guía de usuario](docs/user-guide.md) ·
[Diseño técnico](docs/architecture.md) ·
[Audio Linux](docs/linux-audio.md) ·
[Audio Windows](docs/windows-audio.md) ·
[Audio macOS](docs/macos-audio.md) ·
[App móvil](docs/mobile-app.md) ·
[Releases](docs/releases.md) ·
[Roadmap](docs/roadmap.md)

---

## English

### What is VoxBridge?

VoxBridge listens to your microphone and the other party's audio, transcribes
phrases and translates them between **Spanish and English** in near real
time, and speaks the translation aloud with a synthetic voice. With explicit
consent it can use **your own cloned voice** (local XTTS) as the output voice.

- **Desktop:** *VoxBridge Studio* is a local-only (loopback) interface that
  drives the real pipeline: audio devices, routes, streaming bilingual
  captions, pronunciation practice, audio-file processing, Model Studio
  (local models and voice cloning), Hex integration, and an opt-in, locally
  encrypted meeting history.
- **Mobile:** a responsive web app with Android/iOS hosts makes **WebRTC calls
  between two phones** with captions and translation. Audio can be processed
  on **your own desktop** (private mode) or sent as original audio only.
- **Privacy first:** audio is **never recorded** automatically; every capture
  requires explicit activation; cloud inference is optional and visible;
  history is opt-in and encrypted on-device.

### What's included?

- **CLI and C++17 audio core**, tested and dependency-free.
- **Studio** (local web UI) with 300+ automated tests.
- **Local models:** Whisper (ASR), OPUS-MT (translation), Piper (voice),
  Flite (built-in English) and XTTS (voice cloning, optional).
- **Hex:** independent integration as a local transcription engine.
- **Installers** for Linux, macOS and Windows, plus a multi-platform binary
  release pipeline.

### Install

Requires **CPython 3.12** (3.11 supported; 3.13+ not qualified). See the
[Spanish section](#instalación) or the
[desktop installation guide](docs/install-desktop.md) for all platforms and
optional features (`--clone`, `--voice-vault`, `--cloud`, `--signaling`).

### Current status (honest, 0.2.0)

- ✅ **Linux:** validated on real hardware, including Bluetooth recovery and
  PipeWire/Pulse routes.
- ⚠️ **Windows/macOS:** adapters implemented; native build and hardware
  validation pending.
- ⚠️ **Mobile:** client and Android/iOS hosts implemented; physical-device
  and store acceptance pending.
- ⚠️ **XTTS cloning:** works locally; CPU latency for live calls is
  unmeasured.

### Docs

[User guide](docs/user-guide.md) ·
[Architecture](docs/architecture.md) ·
[Mobile app](docs/mobile-app.md) ·
[Releases](docs/releases.md) ·
[Roadmap](docs/roadmap.md)

---

### Ownership

Private repository; project license not yet selected. External components
retain their own licenses. No third-party model weights are bundled.