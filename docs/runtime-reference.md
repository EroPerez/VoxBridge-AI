# Referencia de ejecución

Generada con `python3 scripts/update_architecture.py`. Edita el código o el generador y vuelve a ejecutarlo.

[Arquitectura](architecture.md) · [Señalización](mobile-signaling.md) · [Vinculación](mobile-pairing.md)

## Adaptadores predeterminados de Studio

Valores de [BACKENDS](../voxbridge/studio.py). Las opciones adicionales como JACK se describen en [audio](audio-backends.md).

| Plataforma de Python | Adaptador |
|---|---|
| `darwin` | `coreaudio` |
| `linux` | `pipewire-pulse` |
| `win32` | `wasapi` |

## Parámetros de procesamiento y señalización

| Parámetro | Valor | Unidad |
|---|---:|---|
| [`FRAME`](../voxbridge/pipeline.py) | 640 | bytes por trama |
| [`MAX_SEGMENT_FRAMES`](../voxbridge/pipeline.py) | 300 | tramas por segmento |
| [`SILENCE_FRAMES`](../voxbridge/pipeline.py) | 20 | tramas de silencio por defecto |
| [`MAX_QUEUE`](../voxbridge/live.py) | 4 | elementos en cola |
| [`MAX_AGE`](../voxbridge/live.py) | 20 | segundos |
| [`SUPPORTED_API_VERSION`](../voxbridge/hex_api.py) | 2 | versión de API |
| [`ROOM_TTL`](../voxbridge/signaling.py) | 1200 | segundos por sala |
| [`MAX_ROOMS`](../voxbridge/signaling.py) | 100 | salas |
| [`MAX_MESSAGE`](../voxbridge/signaling.py) | 65536 | bytes por mensaje |
| [`MAX_MESSAGES`](../voxbridge/signaling.py) | 300 | mensajes por participante |

## Rutas explícitas del servidor móvil

Registro de [aiohttp](../voxbridge/signaling.py). Los métodos GET también pueden iniciar conexiones WebSocket.
Consulta las operaciones de `/pair/{action}` en [Pairing.handle](../voxbridge/pairing.py).
Estas rutas pertenecen al servicio móvil. Studio mantiene su API de administración en loopback.

| Método | Ruta | Manejador |
|---|---|---|
| `GET` | `/ca.crt` | `self.ca_cert` |
| `POST` | `/listeners` | `self.create` |
| `POST` | `/meeting-mics` | `self.create` |
| `GET` | `/meeting-mics/{room}` | `self.microphone` |
| `GET` | `/mobile/` | `self.mobile_asset` |
| `GET` | `/mobile/{asset}` | `self.mobile_asset` |
| `POST` | `/pair/{action}` | `self.pairing.handle` |
| `POST` | `/rooms` | `self.create` |
| `DELETE` | `/rooms/{room}` | `self.delete` |
| `GET` | `/rooms/{room}/{role}` | `self.connect` |
| `HEAD` | `/rooms/{room}/{role}/infer` | `self.infer` |
| `POST` | `/rooms/{room}/{role}/infer` | `self.infer` |
