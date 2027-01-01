# Arquitectura de VoxBridge AI

Studio coordina procesos en el ordenador del usuario. La sesión de escritorio funciona sin iniciar el servidor móvil. Al habilitarlo, el PC también puede procesar frases del teléfono con modelos locales. El teléfono conserva la captura, la reproducción y los controles de su sesión.

[Contratos extraídos del código](runtime-reference.md) · [Guía de uso](user-guide.md) · [Validación de hardware](hardware-validation.md) · [Hoja de ruta](roadmap.md)

## Procesos y límites de red

```mermaid
flowchart TD
    UI["Ventana de Studio o navegador"] -->|HTTP local| S["Studio en Python"]
    S -->|Inicia| A["Adaptador de audio del sistema"]
    A <--> L["Procesamiento de voz en vivo"]
    S --> F["Trabajo de archivo"]
    S <-->|Control y sincronización| M["Servidor móvil opcional"]
    C["Android, iOS o navegador"] <-->|HTTPS y WSS en LAN| M
    M --> I["Inferencia privada por perfil"]
    I --> V["Salida opcional a una reunión"]
```

- [Studio](../voxbridge/studio.py) escucha en `127.0.0.1` con puerto dinámico y un token temporal. La [ventana nativa](../voxbridge/desktop_window.py) carga la [interfaz web](../voxbridge/ui/app.js) en otro proceso. El navegador sirve de alternativa. El panel Tk de [desktop.py](../voxbridge/desktop.py) es una entrada distinta.
- El [servidor móvil](../voxbridge/signaling.py) usa Python y aiohttp. Studio puede iniciarlo como proceso hijo y también existe una entrada por CLI. La dirección del servidor móvil es la que recibe el teléfono. Mantén en el PC el enlace de administración de Studio y el token del servidor.
- Para exponer el servicio en la red local desde Studio se requiere consentimiento y TLS. El descubrimiento mDNS opcional anuncia el servicio. Cada dispositivo necesita autorización independiente. La app Android confía en las autoridades del sistema. Con una CA local verificada, usa un navegador que confíe en ella. Consulta la [guía de vinculación](mobile-pairing.md).

## Cómo viaja el audio de escritorio

| Canal | Fuente seleccionada | Salida en modo traducción |
|---|---|---|
| Saliente | Micrófono físico | Voz sintetizada hacia la entrada virtual que usa la reunión |
| Entrante | Audio de la llamada o del contenido | Subtítulos y, si se activa, voz en los auriculares |

El [adaptador de plataforma](audio-backends.md) conecta los dispositivos. La implementación depende del sistema. Windows utiliza WASAPI. El [núcleo PCM C++17](../native/audio-core/src/vox_audio.cpp) interviene en las rutas de Windows, Linux y JACK. macOS usa CoreAudio mediante PortAudio y sounddevice. Linux utiliza PipeWire-Pulse o PulseAudio y ofrece JACK como opción. Consulta las rutas de [Linux](linux-audio.md), [Windows](windows-audio.md) y [macOS](macos-audio.md) antes de elegir entradas y salidas.

El [trabajador de voz](../voxbridge/live.py) procesa frases con colas acotadas. Si se satura una cola puede descartar frases y comunicarlo. La [reproducción](../voxbridge/playback.py) gestiona audio de duración variable. La [cancelación de eco](../voxbridge/echo.py) es opcional. Para evitar realimentación, separa el retorno de la llamada de la salida sintetizada.

## Procesamiento y modelos

```mermaid
flowchart TD
    P["Frase PCM"] --> ASR["Reconocimiento de voz"]
    ASR --> O["Texto original"]
    O --> T["Traducción"]
    O --> N["Normalización de pronunciación"]
    O --> C["Subtítulos"]
    T --> C
    T --> S["Síntesis"]
    N --> S
    S --> R["Audio de salida"]
```

El [pipeline](../voxbridge/pipeline.py) trabaja con PCM mono de 16 bits a 16 kHz en tramas de 20 ms. El modo y los idiomas determinan las etapas activas. La latencia incluye la segmentación y la inferencia. Las vistas previas dependen del proveedor. En directo, la [segmentación](../voxbridge/vad.py) exige volumen suficiente y voz reconocida por Silero. Las latencias se miden desde el fin del habla.

Un perfil puede delegar el recorrido completo en un [servidor de voz a voz](../voxbridge/remote_s2s.py): Gufo, Seamless Driver o un [servidor Realtime](../voxbridge/remote_realtime.py) usado como intérprete. Consulta la [guía](user-guide.md#server-profiles-in-model-studio).

[Model Studio](../voxbridge/model_studio.py) gestiona componentes y perfiles. Los [proveedores](../voxbridge/providers.py) incluyen Whisper o Hex para transcripción, Marian para traducción y Piper, Flite o XTTS para síntesis. El [adaptador Hex](../voxbridge/hex_api.py) serializa las frases ante el límite de un flujo simultáneo. La clonación requiere autorización y utiliza el [almacén de voces](../voxbridge/voice_vault.py).

La sesión en vivo y la [inferencia móvil](../voxbridge/mobile_inference.py) reutilizan código. Cada perfil móvil carga su propio motor y consume memoria adicional. El procesamiento de archivos también puede ejecutarse desde la CLI. [offline.py](../voxbridge/offline.py) usa Bubblewrap en Linux para el modo estricto. Si el sistema no permite crear el espacio de nombres de red, falla el inicio. Esta opción no aísla los archivos ni los sockets Unix.

## Tres usos del móvil

| Uso | Comunicación | Dónde se procesa |
|---|---|---|
| Llamada entre dos participantes | La señalización intercambia SDP e ICE por WebSocket. WebRTC transporta el audio entre clientes, con TURN si se configura. | El cliente gestiona el audio. La inferencia privada opcional envía frases al PC por separado. |
| Escuchar y traducir | El cliente envía frases autorizadas y recibe texto o voz. | El perfil local del PC ejecuta las etapas solicitadas. |
| Mi PC y reuniones | El móvil consulta subtítulos autorizados, solicita detener una sesión o envía voz para la entrada de la reunión. | Studio publica el estado de la sesión. El [puente de micrófono](../voxbridge/meeting_mic.py) reproduce las frases procesadas en el dispositivo configurado. |

Android (Java) e iOS (Swift) alojan el cliente web en una WebView. El modo de reunión usa el audio del PC. No captura llamadas de otras aplicaciones del teléfono. Consulta [cliente móvil](mobile-app.md) y [protocolo de señalización](mobile-signaling.md).

### Ciclo de una autorización

1. Studio solicita una invitación de un solo uso. El [cliente móvil](../voxbridge/mobile/pair.js) presenta el secreto al [servicio de vinculación](../voxbridge/pairing.py).
2. El usuario compara los códigos y concede permisos separados de escucha, micrófono, subtítulos o parada. Los tiempos de vigencia se detallan en la [guía de vinculación](mobile-pairing.md).
3. El servidor vincula subtítulos y parada a la sesión autorizada. Repite una parada pendiente mientras Studio siga anunciando esa sesión. Studio comprueba su identidad antes de actuar.
4. Al revocar, el servidor retira los pases de todos los perfiles antes de cerrar las conexiones. Si falla la comunicación, el teléfono permite reintentar la desvinculación. También se puede revocar desde Studio.

## Datos y verificación

El [historial](../voxbridge/history.py) es opcional y utiliza SQLite con contenido cifrado. La grabación de audio requiere consentimiento adicional. [MCP](../voxbridge/mcp.py) ofrece consultas de solo lectura. Los perfiles híbridos de escritorio pueden recurrir a servicios externos. La inferencia móvil exige un perfil local. Seleccionar modelos locales por sí solo no certifica el aislamiento de red de las dependencias.

Las pruebas de navegador cubren la interacción con datos de prueba. La aceptación en dispositivos reales, la latencia y el aislamiento requieren mediciones separadas. Consulta [criterios de producción](production-readiness.md) y [evidencia histórica](test-evidence.md).

## Cómo mantener esta documentación

Al cambiar un proceso, permiso, ruta de audio o proveedor, revisa el flujo afectado aquí, su guía y el resumen bilingüe del [README](../README.md). Registra objetivos futuros en la [hoja de ruta](roadmap.md). El [diseño inicial](https://github.com/EroPerez/VoxBridge-AI/blob/b6114b9b73fc30dc6230d4488275c7771787b366/docs/architecture.md) conserva las propuestas y metas originales.

Ejecuta desde la raíz con Python 3.11 o 3.12.

```sh
python3 scripts/update_architecture.py
python3 -m unittest discover -s tests -p test_documentation.py
```

El primer comando regenera la referencia técnica. El segundo comprueba su vigencia, enlaces locales y rutas del diagrama en la suite de CI. Las descripciones de comportamiento y los resultados de hardware requieren revisión humana.
