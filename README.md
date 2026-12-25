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

[Arquitectura actual](docs/architecture.md) · [Contratos del código](docs/runtime-reference.md) · [Vincular el móvil](docs/mobile-pairing.md)

Studio administra las sesiones en el PC. El servidor móvil opcional permite compartir modelos locales, subtítulos y la salida de voz con dispositivos autorizados.

Studio manages sessions on the PC. Its optional mobile server lets authorized devices use local models, receive captions and send speech into a desktop meeting.

```mermaid
flowchart TD
    UI["Desktop UI"] --> S["Studio on localhost"]
    S --> A["Platform audio adapter"]
    A <--> L["Live speech worker"]
    S --> F["File processing"]
    S <-->|Session state| M["Optional mobile server"]
    C["Android, iOS or browser"] <-->|HTTPS and WSS| M
    M --> I["Private inference"]
    I --> V["Meeting microphone"]
    L --> P["Speech pipeline"]
    F --> P
    I --> P
    P --> E["Model providers"]
```

<details>
<summary>Mapa de componentes y código fuente / Component map and source files</summary>

```mermaid
flowchart TD

subgraph group_desktop["Desktop sessions"]
  node_studio["Studio control<br/>[studio.py]"]
  node_desktop_ui["Studio interface<br/>[app.js]"]
  node_live["Live session<br/>[live.py]"]
  node_offline["Linux network isolation<br/>[offline.py]"]
  node_files["File processing<br/>[__main__.py]"]
end

subgraph group_speech["Speech processing"]
  node_pipeline["Phrase pipeline<br/>[pipeline.py]"]
  node_providers["Inference providers<br/>[providers.py]"]
  node_playback["Audio playback<br/>[playback.py]"]
  node_echo["Echo cancellation<br/>[echo.py]"]
end

subgraph group_models["Models and data"]
  node_model_studio["Model settings<br/>[model_studio.py]"]
  node_install_models["Model installation<br/>[install_models.py]"]
  node_hex["Hex transcription<br/>[hex_api.py]"]
  node_history[("Meeting history<br/>[history.py]")]
  node_voice_vault[("Voice vault<br/>[voice_vault.py]")]
  node_mcp["Read-only MCP<br/>[mcp.py]"]
  node_glossary["Glossary<br/>[glossary.py]"]
  node_pronunciation["Pronunciation<br/>[pronunciation.py]"]
end

subgraph group_mobile["Mobile calls"]
  node_mobile_app["Mobile call client<br/>[app.js]"]
  node_mobile_audio["Mobile audio<br/>[audio.js]"]
  node_signaling["WebRTC signaling<br/>[signaling.py]"]
  node_mobile_inference["Private inference"]
  node_pairing["Device grants"]
  node_pair_ui["Mi PC"]
  node_meeting["Meeting microphone"]
  node_android_host["Android host<br/>[MainActivity.java]"]
  node_ios_host["iOS host<br/>[VoxBridgeApp.swift]"]
end

subgraph group_audio["Audio backends"]
  node_linux_bridge["Linux audio bridge<br/>[bridge.py]"]
  node_jack_bridge["JACK bridge<br/>[bridge.py]"]
  node_mac_bridge["macOS bridge<br/>[bridge.py]"]
  node_windows_bridge["Windows bridge<br/>[bridge.py]"]
  node_native_core["PCM audio core<br/>[vox_audio.cpp]"]
end

node_user(("User"))
node_mobile_user(("Call participant"))

node_user -->|"uses"| node_desktop_ui
node_desktop_ui -->|"controls"| node_studio
node_studio -->|"dispatches files"| node_files
node_files --> node_pipeline
node_studio -.->|"strict offline mode"| node_offline
node_live -->|"processes phrases"| node_pipeline
node_pipeline -->|"calls inference"| node_providers
node_studio -->|"configures models"| node_model_studio
node_studio -->|"manages history"| node_history
node_history -->|"uses vault"| node_voice_vault
node_history -->|"uses providers"| node_providers
node_studio -.->|"offers server"| node_mcp
node_studio -.->|"offers Hex"| node_hex
node_model_studio -->|"preflights"| node_hex
node_providers -->|"uses transcription"| node_hex
node_providers -->|"uses glossary"| node_glossary
node_providers -->|"uses voice data"| node_voice_vault
node_studio -->|"installs models"| node_install_models
node_model_studio -->|"reads configuration"| node_providers
node_studio -.->|"offers comparison"| node_pronunciation
node_studio -->|"starts"| node_linux_bridge
node_linux_bridge -->|"uses"| node_live
node_linux_bridge --> node_playback
node_linux_bridge --> node_native_core
node_studio -->|"starts"| node_jack_bridge
node_jack_bridge -->|"uses"| node_live
node_jack_bridge --> node_native_core
node_studio -->|"starts"| node_mac_bridge
node_mac_bridge -->|"uses"| node_live
node_mac_bridge --> node_playback
node_studio -->|"starts"| node_windows_bridge
node_windows_bridge -->|"uses"| node_live
node_windows_bridge --> node_playback
node_jack_bridge -->|"uses filter"| node_echo
node_linux_bridge -->|"uses filter"| node_echo
node_mac_bridge -->|"uses filter"| node_echo
node_windows_bridge -->|"uses filter"| node_echo
node_windows_bridge -->|"routes PCM"| node_native_core
node_mobile_user -->|"uses"| node_mobile_app
node_mobile_user --> node_pair_ui
node_studio <-->|"session sync"| node_signaling
node_pair_ui <-->|"HTTPS"| node_signaling
node_signaling --> node_pairing
node_signaling --> node_meeting
node_meeting -->|"requests speech"| node_mobile_inference
node_mobile_app -->|"processes audio"| node_mobile_audio
node_mobile_app -->|"connects calls"| node_signaling
node_signaling -->|"dispatches inference"| node_mobile_inference
node_mobile_inference -->|"processes phrases"| node_pipeline
node_mobile_inference -->|"loads providers"| node_providers
node_android_host -.->|"hosts client"| node_mobile_app
node_ios_host -.->|"hosts client"| node_mobile_app

click node_files "https://github.com/EroPerez/VoxBridge-AI/blob/main/voxbridge/__main__.py"
click node_pairing "https://github.com/EroPerez/VoxBridge-AI/blob/main/voxbridge/pairing.py"
click node_pair_ui "https://github.com/EroPerez/VoxBridge-AI/blob/main/voxbridge/mobile/pair.js"
click node_meeting "https://github.com/EroPerez/VoxBridge-AI/blob/main/voxbridge/meeting_mic.py"
click node_studio "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/studio.py"
click node_desktop_ui "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/ui/app.js"
click node_live "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/live.py"
click node_offline "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/offline.py"
click node_pipeline "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/pipeline.py"
click node_providers "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/providers.py"
click node_playback "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/playback.py"
click node_echo "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/echo.py"
click node_model_studio "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/model_studio.py"
click node_install_models "https://github.com/eroperez/voxbridge-ai/blob/main/scripts/install_models.py"
click node_hex "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/hex_api.py"
click node_history "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/history.py"
click node_voice_vault "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/voice_vault.py"
click node_mcp "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/mcp.py"
click node_glossary "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/glossary.py"
click node_pronunciation "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/pronunciation.py"
click node_linux_bridge "https://github.com/eroperez/voxbridge-ai/blob/main/adapters/linux/bridge.py"
click node_jack_bridge "https://github.com/eroperez/voxbridge-ai/blob/main/adapters/jack/bridge.py"
click node_mac_bridge "https://github.com/eroperez/voxbridge-ai/blob/main/adapters/macos/bridge.py"
click node_windows_bridge "https://github.com/eroperez/voxbridge-ai/blob/main/adapters/windows/bridge.py"
click node_native_core "https://github.com/eroperez/voxbridge-ai/blob/main/native/audio-core/src/vox_audio.cpp"
click node_mobile_app "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/mobile/app.js"
click node_mobile_audio "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/mobile/audio.js"
click node_signaling "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/signaling.py"
click node_mobile_inference "https://github.com/eroperez/voxbridge-ai/blob/main/voxbridge/mobile_inference.py"
click node_android_host "https://github.com/eroperez/voxbridge-ai/blob/main/mobile/android/app/src/main/java/com/voxbridge/mobile/MainActivity.java"
click node_ios_host "https://github.com/eroperez/voxbridge-ai/blob/main/mobile/ios/VoxBridge/VoxBridgeApp.swift"

classDef toneNeutral fill:#f8fafc,stroke:#334155,stroke-width:1.5px,color:#0f172a
classDef toneBlue fill:#dbeafe,stroke:#2563eb,stroke-width:1.5px,color:#172554
classDef toneAmber fill:#fef3c7,stroke:#d97706,stroke-width:1.5px,color:#78350f
classDef toneMint fill:#dcfce7,stroke:#16a34a,stroke-width:1.5px,color:#14532d
classDef toneRose fill:#ffe4e6,stroke:#e11d48,stroke-width:1.5px,color:#881337
classDef toneIndigo fill:#e0e7ff,stroke:#4f46e5,stroke-width:1.5px,color:#312e81
classDef toneTeal fill:#ccfbf1,stroke:#0f766e,stroke-width:1.5px,color:#134e4a
class node_studio,node_desktop_ui,node_live,node_offline,node_files,node_user toneBlue
class node_pipeline,node_providers,node_playback,node_echo toneAmber
class node_model_studio,node_install_models,node_hex,node_history,node_voice_vault,node_mcp,node_glossary,node_pronunciation toneMint
class node_mobile_app,node_mobile_audio,node_signaling,node_mobile_inference,node_pairing,node_pair_ui,node_meeting,node_android_host,node_ios_host toneRose
class node_linux_bridge,node_jack_bridge,node_mac_bridge,node_windows_bridge,node_native_core,node_mobile_user toneIndigo
```

</details>

---

## Español

### ¿Qué es VoxBridge?

VoxBridge escucha tu micrófono y el audio de la otra persona, transcribe
frases y las traduce entre **español e inglés** en tiempo casi real, y lee la
traducción en voz alta con una voz sintética. Con tu consentimiento explícito
puede usar **tu propia voz clonada** (NeuTTS local) como voz de salida.

- **Escritorio:** *VoxBridge Studio* es una interfaz local (solo loopback) que
  controla el pipeline real: dispositivos de audio, rutas, subtítulos
  bilingües en streaming, práctica de pronunciación, procesamiento de archivos
  de audio, Model Studio (modelos locales y clonación de voz), integración con
  Hex e historial de reuniones cifrado y opcional.
- **Móvil:** una app web responsiva con hosts Android/iOS hace **llamadas
  WebRTC entre dos teléfonos** con subtítulos y traducción. Puede procesar el
  audio en **tu propio escritorio** (modo privado) o solo enviar audio original.
  En **Mi PC**, vincula el móvil por QR para ver subtítulos o hablar en una reunión del ordenador.
- **Privacidad primero:** el audio **nunca se graba** de forma automática; toda
  captura requiere activación explícita; no hay nube obligatoria (la
  inferencia en la nube es opcional y visible); el historial es opt-in y
  cifrado localmente.

### ¿Qué incluye?

- **CLI y núcleo de audio C++17** probado y sin dependencias externas.
- **Studio** (interfaz web local) con pruebas automatizadas de sesión y navegador.
- **Modelos locales:** Whisper (reconocimiento), OPUS-MT (traducción),
  Piper (voz), Flite (inglés integrado) y NeuTTS (clonación, opcional).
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

Opciones adicionales del instalador: `--clone` (motor de clonación NeuTTS),
`--voice-vault`, `--cloud`, `--signaling` (servidor de llamadas móviles).
La guía completa está en [docs/install-desktop.md](docs/install-desktop.md).

#### Instalación manual desde el código

Si prefieres instalar las dependencias a mano, usa los locks con hashes
(`locks/*.txt`): están completamente fijados y `--require-hashes` verifica el
SHA-256 de cada paquete contra PyPI. Los `requirements-*.txt` son solo la
entrada editable de rangos que usa el generador; no los instales directamente.

```sh
# 1. Entorno virtual con CPython 3.11 o 3.12
python3.12 -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate

# 2. Stack base (obligatorio)
python -m pip install --require-hashes -r locks/local.txt
python -m pip check

# 3. Opcionales: instala solo los locks de las funciones que vayas a usar
python -m pip install --require-hashes -r locks/pronunciation.txt  # evaluación de pronunciación
python -m pip install --require-hashes -r locks/voice-vault.txt    # perfil de voz cifrado
python -m pip install --require-hashes -r locks/clone.txt          # clonación NeuTTS
python -m pip install --require-hashes -r locks/cloud.txt          # proveedores en la nube
python -m pip install --require-hashes -r locks/signaling.txt      # señalización de llamadas móviles
python -m pip install --require-hashes -r locks/model-install.txt  # descarga/verificación de modelos
# Salida de audio por plataforma:
#   macOS:   python -m pip install --require-hashes -r locks/macos.txt
#   Windows: python -m pip install --require-hashes -r locks/windows.txt

# 4. Comprobar e iniciar
python scripts/check_install.py
./VoxBridge.sh                # Windows: .\VoxBridge.cmd
# o directamente: python -m voxbridge.studio
```

Los locks cubren Linux, macOS y Windows en x64 y arm64 con CPython 3.11;
`locks/clone.txt` y `locks/phoneme.txt` requieren macOS 14 o superior en
Apple Silicon. Detalles y regeneración tras cambiar un rango:
[locks/README.md](locks/README.md).

### Estado actual

- ✅ **Linux:** verificado con hardware real, incluida recuperación Bluetooth
  y rutas de audio PipeWire/Pulse.
- ⚠️ **Windows/macOS:** adaptadores implementados. Falta validar las rutas en hardware físico.
- ⚠️ **Móvil:** cliente y hosts Android/iOS implementados; validación en
  dispositivos físicos y tiendas pendientes.
- ⚠️ **Clonación NeuTTS:** funciona en local; la latencia en CPU para llamadas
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
consent it can use **your own cloned voice** (local NeuTTS) as the output voice.

- **Desktop:** *VoxBridge Studio* is a local-only (loopback) interface that
  drives the real pipeline: audio devices, routes, streaming bilingual
  captions, pronunciation practice, audio-file processing, Model Studio
  (local models and voice cloning), Hex integration, and an opt-in, locally
  encrypted meeting history.
- **Mobile:** a responsive web app with Android/iOS hosts makes **WebRTC calls
  between two phones** with captions and translation. Audio can be processed
  on **your own desktop** (private mode) or sent as original audio only.
  Use **Mi PC** to pair via QR, follow captions or speak in a desktop meeting.
- **Privacy first:** audio is **never recorded** automatically; every capture
  requires explicit activation; cloud inference is optional and visible;
  history is opt-in and encrypted on-device.

### What's included?

- **CLI and C++17 audio core**, tested and dependency-free.
- **Studio** (local web UI) with automated session and browser tests.
- **Local models:** Whisper (ASR), OPUS-MT (translation), Piper (voice),
  Flite (built-in English) and NeuTTS (voice cloning, optional).
- **Hex:** independent integration as a local transcription engine.
- **Installers** for Linux, macOS and Windows, plus a multi-platform binary
  release pipeline.

### Install

Requires **CPython 3.12** (3.11 supported; 3.13+ not qualified). See the
[Spanish section](#instalación) or the
[desktop installation guide](docs/install-desktop.md) for all platforms and
optional features (`--clone`, `--voice-vault`, `--cloud`, `--signaling`).

#### Manual install from source

To install the dependencies by hand, use the hashed locks (`locks/*.txt`):
they are fully pinned and `--require-hashes` verifies each package's SHA-256
against PyPI. The `requirements-*.txt` files are only the editable range
inputs used by the generator; do not install them directly.

```sh
# 1. Virtual environment with CPython 3.11 or 3.12
python3.12 -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate

# 2. Base stack (required)
python -m pip install --require-hashes -r locks/local.txt
python -m pip check

# 3. Optional: install only the locks for the features you use
python -m pip install --require-hashes -r locks/pronunciation.txt  # pronunciation assessment
python -m pip install --require-hashes -r locks/voice-vault.txt    # encrypted voice profile
python -m pip install --require-hashes -r locks/clone.txt          # NeuTTS voice cloning
python -m pip install --require-hashes -r locks/cloud.txt          # cloud providers
python -m pip install --require-hashes -r locks/signaling.txt      # mobile call signaling
python -m pip install --require-hashes -r locks/model-install.txt  # model download/verification
# Platform audio output:
#   macOS:   python -m pip install --require-hashes -r locks/macos.txt
#   Windows: python -m pip install --require-hashes -r locks/windows.txt

# 4. Check and launch
python scripts/check_install.py
./VoxBridge.sh                # Windows: .\VoxBridge.cmd
# or directly: python -m voxbridge.studio
```

The locks cover Linux, macOS and Windows on x64 and arm64 with CPython 3.11;
`locks/clone.txt` and `locks/phoneme.txt` require macOS 14+ on Apple Silicon.
Details and how to regenerate after editing a range:
[locks/README.md](locks/README.md).

### Current status

- ✅ **Linux:** validated on real hardware, including Bluetooth recovery and
  PipeWire/Pulse routes.
- ⚠️ **Windows/macOS:** adapters implemented. Physical audio routing still needs validation.
- ⚠️ **Mobile:** client and Android/iOS hosts implemented; physical-device
  and store acceptance pending.
- ⚠️ **NeuTTS cloning:** works locally; CPU latency for live calls is
  unmeasured.

### Docs

[User guide](docs/user-guide.md) ·
[Architecture](docs/architecture.md) ·
[Mobile app](docs/mobile-app.md) ·
[Device pairing](docs/mobile-pairing.md) ·
[Releases](docs/releases.md) ·
[Roadmap](docs/roadmap.md)

---

### Ownership

Copyright (C) 2026 Erodis Pérez Michel.

VoxBridge is free software: you can redistribute it and/or modify it under the
terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version. It is distributed WITHOUT ANY WARRANTY. See [LICENSE](LICENSE).

External components retain their own licenses; compiled desktop packages include
Piper (GPL-3.0-or-later). No third-party model weights are bundled.