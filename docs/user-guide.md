# VoxBridge AI — Studio and command line

Start Studio with `python -m voxbridge.studio` after [desktop installation](install-desktop.md). The optional Tk panel (`python -m voxbridge.desktop`) is a separate interface. Use Studio for device pairing, model profiles and meeting history.

| Goal | Start here |
|---|---|
| Route desktop audio | [Linux](linux-audio.md), [Windows](windows-audio.md), [macOS](macos-audio.md) |
| Use a phone with an existing PC session | [Mi PC and QR pairing](mobile-pairing.md) |
| Call another VoxBridge user | [Mobile calls](mobile-app.md) |
| Understand processes and permissions | [Architecture](architecture.md) |

## Quick start (Linux, English speech synthesis without model downloads)

Install FFmpeg with libflite support, Python 3.11 or 3.12 and, for the optional Tk panel, Tk.
```sh
python3 -m voxbridge speak --config configs/flite-en.json --text "I have no blockers today." --target en --output spoken.wav
python3 -m voxbridge.desktop
```

The WAV output must not already exist. Text passed as command arguments may be visible in process listings: do not include sensitive content. In Studio, open **Archivos de audio** and drop or select a single audio file (up to 60 seconds and 64 MiB). Choose the source and output languages independently of live calls. Matching languages use standard pronunciation. Click a model row to edit the file profile in Model Studio. Process the clip, preview it and select **Descargar WAV** before leaving or changing the clip, languages or models. The browser sends the audio to the authenticated loopback server, which uses a temporary directory for input and output and removes it at the end of the request. A hybrid profile requires separate permission for external processing. Original preview depends on browser codec support. Flite stores its input text in an anonymous Linux memory file, not a persistent text file.

## Local AI installation

Use the [platform installation scripts](install-desktop.md). For manual setup, CPython 3.12 or 3.11 is required (3.13+ unsupported):
```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes -r locks/local.txt
python scripts/check_model_stack.py
```
Install FFmpeg on PATH. Obtain and verify trusted model weights separately (no automatic download in runtime):
- Whisper CTranslate2 multilingual model such as Systran/faster-whisper-base; directory contains model.bin, config.json, tokenizer.json.
- Two OPUS-MT Marian models (EN→ES and ES→EN), converted with ct2-opus-mt-converter --model_dir ORIGINAL --output_dir ct2. Retain source.spm and target.spm for each direction.
- Piper voice ONNX and adjacent ONNX JSON for each desired language, following https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/CLI.md. Verify model and package licenses before distribution.
- Optional speech rate: set `"rate"` (0.5–2.0) in the `tts` section of your profile to time-stretch synthesized speech without changing pitch (FFmpeg atempo). Out-of-range values fail closed and the 60-second output bound applies after stretching; it works for Piper, Flite and NeuTTS alike.
Copy configs/local.example.json to a new private configuration file and edit the model paths. Paths are relative to the config file, not current directory. Never commit model weights or personal reference audio.
```sh
python3 -m voxbridge translate --config configs/local.example.json --source es --target en --text "Hoy no tengo bloqueos."
python3 -m voxbridge process --config configs/local.example.json --source es --target en --input example.wav --output translated.wav
```
Set source/target both en for re-synthesis with standardized pronunciation. This is not a phoneme-level assessment and does not guarantee ASR fidelity. File processor bounds audio to 60 seconds; output has a maximum 25 seconds per segment and no overwrites.
Optional glossary: set a top-level `"glossary"` path in your profile config to a bounded JSON file with per-direction term maps (see `configs/glossary.example.json`). Glossary terms are masked before translation and restored afterwards; restoration is verified and phrases fail closed if the model invents or loses a placeholder. Protection depends on the translation model preserving distinctive placeholder tokens; measure adequacy on your own data before relying on it for critical terminology.
Optional filler cleanup: set a top-level `"fillers": true` in your profile config for the conservative built-in es/en filler lists, or point it at a bounded JSON file (see `configs/fillers.example.json`) to extend them. Cleanup applies only to final transcripts — never to partial captions — before translation and synthesis, and it is off by default so verbatim output remains the contract. An utterance made only of fillers is dropped like silence.

## Live Linux speech interpretation
Follow docs/linux-audio.md; compile the shared native library, then run:
```sh
make shared
python3 adapters/linux/bridge.py devices
python3 adapters/linux/bridge.py start --mic MIC_ID --headphones SINK_ID --config configs/local.example.json --my-language es --their-language en --out-mode translate --in-mode captions --confirm-processed-audio --confirm-original-audio --show-captions
```
Or use the desktop control panel. Select the printed virtual microphone and speaker manually in your meeting app. Each direction can use original, captions (original audio + transcript/translation), translate (synthesized translation only), normalize (same language with synthesized pronunciation), or mute. For pronunciation mode select en/en. No original audio is forwarded in translate/normalize mode. Processed speech is generated by a bounded separate process; phase segmentation uses an adjustable RMS threshold, approximately 400 ms silence and maximum 4-second phrases (adjustable with `--max-segment-ms`). This is consecutive phrase interpretation, not simultaneous word-level speech-to-speech. Speech that ages out is canceled mid-synthesis while the session keeps serving newer speech, and inference and playback queue limits stop the session instead of replaying arbitrarily stale content. Use headphones. Stop and restore meeting devices on error. Audio hardware and latency tests are required before release.

### Echo delay calibration

Live echo cancellation (`--echo-delay-ms`, 0–400 ms, also Studio's echo delay field) needs the machine's real speaker→microphone loop delay. Measure it instead of guessing:

```sh
.venv/bin/python scripts/calibrate_echo.py --source MIC_SOURCE --sink SPEAKER_SINK
```

It plays ~1.3 s of calibration signal (a 1 kHz tone plus three clicks) through the selected sink while recording from the selected microphone, locates the echo and reports the loop delay (±~15 ms), the echo-to-noise ratio and the recommended value; `--json` prints a machine-readable report. Run it at a quiet moment with the same devices the call will use. It exits non-zero when no echo is detectable or the measured delay is outside 0–400 ms, so an unusable setup fails closed with a message. The measurement characterises the physical path, so the same value serves the PipeWire-Pulse, JACK and file-based routes. The estimator library is portable; the CLI drives PulseAudio tools and is Linux-only until the Windows/macOS paths are hardware-validated.

### Live latency and tuning

Measured on the development host (32 cores; whisper-base int8, Marian OPUS-MT int8, Piper medium, `scripts/benchmark.py`): ASR takes ~140–450 ms per phrase depending on length, translation ~40 ms, and Piper streams its first audio chunk in ~100–250 ms. Captions are emitted ahead of audio (text events precede synthesis). After the speaker stops, the perceived delay is dominated by two tunables:

- **Trailing silence (default 400 ms).** A phrase dispatches only after `--vad-silence-ms` of silence (100–1000; the Studio API field is `vadSilenceMs`). Shorter windows feel snappier, but an intra-phrase pause longer than the window splits the phrase.
- **Maximum phrase length (default 4000 ms).** `--max-segment-ms` (160–8000; Studio API field `maxSegmentMs`) force-cuts a phrase that never pauses, bounding worst-case latency: a nonstop speaker is interpreted in ≤4 s pieces instead of one long block. With the Parakeet recogniser the cut instead falls in the quietest stretch of the last 2 s, so it rarely splits a word; the audio after it waits for the next phrase.
- **ASR threads.** An unspecified `threads` key in the ASR config auto-sizes to min(8, cores); measured on 32 cores, 8 threads run ~1.5× faster than 4. An explicit `threads` value always wins (1–64).
- **Live partial captions (`--stream-captions`)**. While a phrase is still being spoken, the worker transcribes the accumulating audio roughly every second and emits provisional text: `VB_EVENT caption_partial` in JSON mode, `[YOU~]`/`[THEM~]` lines in CLI caption mode. Studio always enables this (`streamCaptions: true` on start) and renders a provisional italic row per in-progress channel, labeled *en curso…*, replaced by the final caption when it lands. Partial previews are never recorded, exported or announced: final captions keep flowing to the encrypted history and to a dedicated screen-reader status region, while the transcript list itself is no longer a live region so per-second updates never flood assistive tech. The worker side is strictly best-effort — stale, failed or queue-full partials drop silently and never stop the session; the completed phrase remains the contract for translation and audio. Partials also back off while the inference queue already carries pending work, so they can never push a phrase into a `queue.Full` stop. And they mirror only a phrase actually in progress: frames of the VAD's silent pre-buffer are never sent to the worker, so near-silence cannot produce hallucinated preview rows (recognition models invent speech on quiet input). This makes responsiveness *visible* during speech, but translated audio still waits for the phrase end — word-level simultaneity needs streaming ASR (open task).

The remaining floor is inherent to phrase-based interpretation: nothing dispatches until the speaker pauses (or the 4-second segment cap hits), so continuous speech is interpreted phrase by phrase, not word by word. Simultaneous word-level output would need streaming ASR (partial transcription during speech) and remains an open task.

Diagnostics make the real path visible instead of implied. Each finished phrase emits a `metrics` event (canceled phrases do not). Its fields depend on the route: a captions-only phrase has no `first_audio_ms` or synthesis times.

| Field | Measures |
| --- | --- |
| `latency_ms` | End of speech → phrase finished, including the trailing silence |
| `first_audio_ms` | End of speech → first PCM ready for playback; shown as «Primer audio» in Studio. It does not include the output device |
| `endpoint_ms` | Trailing silence waited before the phrase was dispatched (0 when the length limit cuts during speech) |
| `queue_ms`, `asr_ms`, `translation_ms`, `tts_ms`, `s2st_ms` | Each stage |
| `tts_first_ms` | Synthesis alone: request → first PCM piece |

Numbers recorded before this definition left out the trailing silence, and `first_audio_ms` left out recognition and translation: do not compare them with new ones.

The `engine_ready` diagnostic reports `vad` and `audio_streaming`; the latter is true only for a provider that actually streams synthesis (Piper, NeuTTS).

### Voice detection

A frame counts as speech when it is louder than the threshold **and** Silero recognises a voice, so noise and music no longer open or prolong phrases. The model ships with faster-whisper: nothing is downloaded. Set `"vad"` in a profile to change it:

| `vad` | Behaviour |
| --- | --- |
| `auto` (default) | Silero; volume only, with a warning, if it cannot load |
| `silero` | Silero, or the session fails to start |
| `rms` | Volume only, as before |

This applies to desktop live sessions. The mobile client segments on the phone.

## Parakeet recogniser (experimental)

A profile can transcribe with NVIDIA Parakeet TDT 0.6b v3 (int8 ONNX, CC-BY-4.0) in
place of Whisper. It is not part of the locked dependencies or the model installer.
Install the base model bundle first if you use it: `install_desktop.py --models` skips
its download when `models/` already exists, and then fails verification. For v3:

```sh
python -m pip install onnx-asr==0.14.0
hf download istupakov/parakeet-tdt-0.6b-v3-onnx config.json vocab.txt nemo128.onnx \
  encoder-model.int8.onnx decoder_joint-model.int8.onnx --local-dir models/parakeet-v3
```

Then set `"asr": {"provider": "parakeet", "model": "../models/parakeet-v3"}` in the
profile. Parakeet detects the spoken language itself, so the route language cannot be
forced. Packaged desktop builds do not include it.

**Parakeet Ultra** is [Moondream's post-trained v3](https://huggingface.co/moondream/parakeet-ultra)
(CC-BY-4.0, based on NVIDIA's Parakeet). It loads the same way. The ONNX files are a
[third-party export](https://huggingface.co/Olicorne/parakeet-tdt-0.6b-v3-ultra-onnx)
(CC-BY-4.0) that also rounds weights and disables the `<unk>` token, so the command
pins the tested revision. The two `int8` files must end up beside the others:

```sh
hf download Olicorne/parakeet-tdt-0.6b-v3-ultra-onnx config.json vocab.txt nemo128.onnx \
  int8/encoder-model.int8.onnx int8/decoder_joint-model.int8.onnx \
  --revision 1024c48eabd5238be40858ec784ddd2c67ab0a5a --local-dir models/parakeet-ultra
mv models/parakeet-ultra/int8/*.onnx models/parakeet-ultra/
```

Use `"model": "../models/parakeet-ultra"`, or the `parakeet-ultra.example` profile.
Keep `ultra` in the folder name: Studio uses it to tell the two apart.

On read FLEURS sentences (60 Spanish and 60 English per set, x86 CPU), cut into phrases
as in live mode, Ultra made fewer word errors than v3 (Spanish 8.0 → 5.3 % and
8.6 → 7.6 %; English, volume-normalised, 17.9 → 12.3 % and 22.2 → 14.7 %). Uncut, they
were close. Ultra took about 25 % longer per phrase. Microphone, macOS and Windows use
were not measured.

### One recogniser per language

`asr` may name one recogniser for each spoken language, for example Parakeet for
Spanish and Whisper for English:

```json
"asr": {
  "es": {"provider": "parakeet", "model": "../models/parakeet-v3"},
  "en": {"model": "../models/whisper-base"}
}
```

Both `es` and `en` are required. Each channel uses the recogniser of the language it
listens to, including whether long phrases are cut at a pause. Identical sections
load one model; different ones are both held in memory.

In Studio, **Modelos → Transcripción → Reconocedor por idioma** makes the same choice
for each use (calls, media, files) without editing a profile; `parakeet.example` and
`parakeet-ultra.example` are the ready-made Parakeet entries. A mobile client uses its profile file, not this selector,
and does not support Parakeet: it accepts only local Whisper or Hex.

To compare recognisers on your own recordings, cut into phrases as live mode does:

```sh
python scripts/benchmark_asr.py recordings.tsv --language es --whole \
  --engine base=whisper:models/whisper-base --engine parakeet=parakeet:models/parakeet-v3
```

Each line of the TSV is a 16 kHz mono PCM16 WAV path, a tab and its reference text.

## Hex

En **Integración Hex**, la tarjeta de archivos comprueba si Studio encuentra
el comando local de Hex. La búsqueda usa el `PATH` del servidor y, si este es
mínimo (lanzadores de escritorio o servicios), recurre a las ubicaciones
estándar (`~/.local/bin`, `/usr/local/bin`, `/opt/homebrew/bin`); el acceso a
la API local usa siempre el archivo de descubrimiento, no el `PATH`. Pulsa
**Explorar** y **Transcribir con Hex** para procesar una grabación. El resultado se muestra en Actividad y diagnóstico.
Para usar Hex en directo, pulsa **Consultar modelos** y comprueba su API.
La lista muestra disponibilidad, no confirma que haya un modelo activo ni
que su idioma sea correcto. Elige llamadas o contenido y abre Model Studio.
Solo al seleccionar la tarjeta Hex se cambia la transcripción del destino.
Con aislamiento de red estricto se bloquean las consultas y la transcripción de Hex. Ese aislamiento cubre solo la red: no restringe el sistema de archivos ni los dispositivos, que el motor sigue pudiendo usar.

For local API phrase processing configure configs/hex.example.json; Hex must run, its authenticated local API must be enabled and a compatible model loaded. Verified against the real Hex local API (version 2): only one live stream is allowed upstream — a second concurrent stream is rejected (409 stream-busy) — so the single worker serializes phrases from the two independent channels, matching upstream behavior. The adapter pins the discovery apiVersion and fails closed on unsupported versions. Upstream reports partialTranscripts=false; this adapter therefore returns final transcripts only. The loaded Hex model language must match the configured VoxBridge language, otherwise Hex rejects the stream (409 model-mismatch) with an actionable error; a language-auto model avoids mismatches. It sends 16 kHz PCM and finalizes each phrase. No global output rewriting or saved Hex History is requested. The token is read from the owner-only discovery file and never printed.
For explicit saved file import using installed Hex CLI:
```sh
python3 -m voxbridge hex-import example.wav
```

## Authorized voice cloning

**Desde Studio (recomendado para personas no técnicas):** abre Model Studio → **Clonación de voz**. Ahí puedes (1) instalar el motor de clonación (Neuphonic TTS) y (2) descargar el modelo NeuTTS Mini 1 —ambas acciones son explícitas, locales y piden confirmación—, luego elegir tu muestra WAV, marcar la autorización y pulsar **Crear perfil de clonación**. El perfil queda listo y seleccionable como voz.

- Instalador (dependencia): añade `--clone` (`./scripts/install-linux.sh --clone`, `./scripts/install-macos.sh --clone`, o `install-windows.ps1 -Clone`). Instala NeuTTS (NeuTTS Mini 1, ~130 MB; sin PyTorch ni GPU) dentro de `.venv` y comprueba sus importaciones antes de dar la instalación por terminada.
- El botón **Instalar motor de clonación** usa las mismas dependencias y comprobaciones. Si una instalación anterior quedó incompleta, vuelve a pulsarlo para repararla. También puedes ejecutar `.venv/bin/python scripts/install_clone.py`; con `--check` solo verifica, sin descargar ni cargar modelos.
- El paquete instalado (compilado) **no incluye el runtime NeuTTS**: pip no puede instalar dentro de un binario congelado, así que los botones de clonación quedan deshabilitados con una explicación y la instalación desde código es el camino para clonar. La carpeta `models/` del directorio de datos se crea en el primer arranque, no en la primera descarga.
- Existe una **variante de instalador con clonación** (`voxbridge-…-linux-x64-clone.rpm`, `voxbridge-setup-…-windows-x64-clone.exe`, `voxbridge-…-macos-arm64-clone.dmg`; se publica en cada release y también con `clone_runtime` en ejecuciones manuales del workflow): empaqueta NeuTTS y su runtime nativo en el propio instalador; el modelo NeuTTS Mini 1 se descarga igual bajo demanda tras revisar su licencia.
- El modelo NeuTTS Mini 1 se descarga bajo `models/neutts/` (repo gated en Hugging Face: acepta sus términos y usa `HF_TOKEN`) solo cuando lo pides; revisa la licencia (NeuTTS Open License 1.1) antes de usarlo. La clonación además necesita la transcripción exacta de la muestra.
- La muestra es **tu voz** o una voz con autorización explícita; se referencia en su ruta local (no se sube ni se copia). Confirma el consentimiento en la app; el motor falla cerrado si falta.
 - **Voz por ruta:** la voz clonada se reserva para tu salida ("Tu voz → Salida a la llamada"); la traducción que recibes del interlocutor se sintetiza con la voz neutra Piper del perfil, para que lo recibido nunca suene como tú. Los perfiles creados desde esta versión incluyen las voces neutras estándar en `tts.voices`; en un perfil antiguo añade esa clave (mapa `{"en": "…onnx", "es": "…onnx"}` con voces Piper instaladas) o se mantiene el comportamiento de voz única.

**Manual (avanzado):** instala el motor con `.venv/bin/python scripts/install_clone.py` y los archivos del modelo NeuTTS Mini 1 según la doc oficial, copia `configs/voice-clone.example.json` a un config propio, ajusta rutas y pon `"consent": "own_or_authorized_voice"`. CPU puede ser lento para llamadas en vivo.

## Opt-in encrypted meeting history
Audio is never recorded. With explicit consent, VoxBridge can keep a local, encrypted transcript history of meetings (bilingual captions) with a configurable retention period. Enroll first; this generates a random key stored in the native OS credential vault (Keychain, Secret Service/KWallet, Windows Credential Manager) and creates the database under the VoxBridge data directory:
```sh
python -m voxbridge.history enroll --keyring-profile mi-historial
python -m voxbridge.history list
python -m voxbridge.history show --session 1 --keyring-profile mi-historial
python -m voxbridge.history export --session 1 --format md --output reunion.md --keyring-profile mi-historial
python -m voxbridge.history search --term presupuesto --keyring-profile mi-historial
python -m voxbridge.history prune
python -m voxbridge.history delete --session 1 --confirm-delete
```
Transcript segments are sealed with AES-GCM (scrypt KDF) before storage; only bounded metadata (timestamps, languages, retention, segment count) is stored in clear text so listings never expose content. A locked store refuses transcript reads. In Studio, enable "Grabar la transcripción de esta reunión", confirm the disclosure and enter the keyring profile; a red GRABANDO indicator is visible while recording and the meeting is saved encrypted when the session stops. Expired meetings are pruned automatically on open. Import an existing meeting recording with your local ASR (optionally translated). `--input` accepts a batch of up to 50 files; each file is independent (one failure never stops the rest), providers load once, results are printed as one JSON line per file and the command exits non-zero when any file failed:
```sh
python -m voxbridge.history import --config configs/installed.example.json --input reunion.wav --source es --target en --retention-days 30
python -m voxbridge.history import --config configs/installed.example.json --input dia1.wav dia2.wav dia3.wav --source es
```
An unlocked meeting can be exported to plain text, Markdown or bilingual subtitles (SRT/VTT); `--mono` keeps only the original text. Subtitle timing uses the timestamps recorded during the session, and imported segments without timestamps are placed after the previous cue with a duration estimated from the text length. Export never overwrites an existing file and prints only a bounded summary (path, format, segment count), never the transcript itself.
`search` finds a term across the encrypted history: sessions are decrypted one at a time in memory, match lists and excerpts stay bounded, and nothing is ever written to disk in clear text.
Headless or keyring-less hosts may instead keep the passphrase in an owner-only file and pass `--passphrase-file`. A read-only Model Context Protocol server exposes the history to MCP clients (for example Hex or other assistants); it can only list meetings and read transcripts, never write or delete:
```sh
python -m voxbridge.mcp --keyring-profile mi-historial
```
MCP client configuration example:
```json
{"mcpServers":{"voxbridge-history":{"command":"python","args":["-m","voxbridge.mcp","--keyring-profile","mi-historial"]}}}
```
Inform participants before recording where required by law or organizational policy. Original recordings created by your meeting application remain user-managed and are outside VoxBridge storage.

### Watched folders (opt-in)

A foreground command can watch allowlisted directories and import new recordings as they appear:
```sh
python -m voxbridge.history watch --config configs/installed.example.json --dir ~/incoming --source es --target en --keyring-profile mi-historial
```
`watch` is an explicit opt-in per invocation: you name the directories, the process runs in the foreground until Ctrl-C, and there is no daemon, no autostart and no network (the local ASR profile loads without cloud permission). Files already present at startup are only baselined, never imported — existing recordings stay a deliberate `import --input` action. A file is processed only once its size and modification time are stable across two consecutive scans. Bounds: 1-8 directories, at most `--max-files` imports per cycle (default 10, maximum 50) and a `--max-size` MiB per-file cap (default 64); hidden files, directories and symlinks escaping the allowlist are ignored. `--once` imports the currently eligible files and exits, which suits cron or scripts. Each file prints one bounded JSON line on stdout; transcripts never reach the terminal.

Privacy trade-off: watching a directory means anything dropped into it is transcribed and stored without a further confirmation step. Point `--dir` only at folders you control (a dedicated inbox, for example), and remember the watcher only runs while its terminal is open. `watch` itself never exports, never uploads and never writes outside the encrypted history.

## Optional AI summaries

An unlocked meeting can be summarized by a local or cloud model with explicit consent:
```sh
python -m voxbridge.summarize --session 1 --profile configs/summarize.example.json --keyring-profile mi-historial
```
The profile points at any OpenAI-compatible chat endpoint: Ollama or LM Studio on loopback is local by default, and any other endpoint additionally requires `--allow-cloud` plus its API key (environment variable; a vendor key is never sent to a foreign origin). The transcript goes only to the configured endpoint, truncated with a visible warning past 100k characters; the summary prints to the terminal and can be saved with `--output` (never overwrites, checked before the model call); `--mono` summarizes the original text only. Custom system instructions live in the profile `prompt` or `prompt_file`; the built-in prompt treats the transcript strictly as data. Provider failures fail closed and never modify the stored meeting.

## Optional cloud
Install `locks/cloud.txt` (`pip install --require-hashes -r locks/cloud.txt`), configure a valid API key via environment and use configs/cloud.example.json with --allow-cloud. The app transmits captured phrase audio or transcript/text to OpenAI only for stages explicitly enabled under this profile. Consent, organizational policy, provider pricing and retention apply. It never uses cloud as a fallback from local. The hybrid profile selects cloud ASR and/or cloud translation independently, with local TTS. Disable either flag to keep that stage local. Speech synthesis stays local unless you configure a speech server (below).

## Server profiles in Model Studio

**Model Studio → Servidores** creates, edits, selects and deletes these profiles; no
JSON editing is needed. Three kinds exist:

| Kind | What it replaces | Typical URL |
|---|---|---|
| Speech to speech (three APIs, below) | Transcription, translation and voice | see below |
| Gufo speech with a reference sample | Voice only | the URL shown by `strix-serve ps` |
| OpenAI-compatible speech | Voice only | your server's `/v1` |

With a speech-to-speech profile the server translates and speaks. Choose its API
(`s2st.format`):

| `format` | Server | Typical URL | Original captions |
| --- | --- | --- | --- |
| `gufo-s2st` (default) | Gufo `seamless_server` | `http://127.0.0.1:8095` | Only with local Whisper |
| `seamless-driver` | [Seamless Driver](https://github.com/EroPerez/seamless-driver) daemon, same computer | `http://127.0.0.1:8766` | From the server |
| `openai-realtime` | [speech-to-speech](https://github.com/huggingface/speech-to-speech) `serve` | `http://127.0.0.1:8765` | From the server |

Ticking the local transcription box adds Whisper for the original captions; without
it `gufo-s2st` shows `—`. The server chooses its own voice (`speaker` only applies to
Gufo), so it cannot imitate your sample, and no format normalizes pronunciation in
the same language. SeamlessM4T is licensed CC-BY-NC (non-commercial).

**Seamless Driver** uses its own configured engines and voices. Its daemon answers
only local requests.

**speech-to-speech** is a conversational server used here as an interpreter: VoxBridge
turns its automatic reply off and asks for each translation outside the conversation,
so a phrase never carries the previous ones. Points to keep in mind:

- The translator is a language model. It is told not to answer what it hears, but that
  is not guaranteed.
- The server's turn detection adds delay. With stand-in models, a phrase took about
  1.3 s with default settings and 0.6 s with `--speculative_reopen_ms 100`; real
  models add their own time.
- It serves one session at a time by default. Another connected client makes phrases
  fail until it disconnects.
- Only speech-to-speech was tested, not OpenAI's hosted Realtime service.
- Importing a meeting recording does not work with it; use a local translator.

**Slow models.** Each request waits `timeout` seconds (default 15, maximum 30). Model
Studio has no field for it: add `"timeout": 25` inside `s2st` in the profile file, and
add it again after saving that profile from Studio, which rewrites the file. A live
session also drops any phrase older than 20 seconds, whatever the timeout.

Saved profiles are `configs/server-*.json` (ignored by git). Keys are never written
to them, only the name of an environment variable. `strix-serve` may move a model to
another port when models are added or removed; edit the profile if that happens.

## Speech server and reference voice

`tts.provider: "remote"` sends each translated phrase to `POST {base_url}/audio/speech`. Copy `configs/tts-remote-gufo.example.json` or `configs/tts-remote-openai.example.json` to a new name in `configs/` and restart Studio; the profile appears in the voice selector. **Model Studio → Servidores** creates the same profiles for both formats without editing JSON.

| Field | Meaning |
| --- | --- |
| `format` | `openai` (model, input, voice) or `gufo` (adds `language`, `reference_audio`, `reference_text`) |
| `voice` | A voice the server already knows; optional with a reference sample |
| `reference_wav` or `reference_vault` + `keyring_profile` | Your sample (`gufo` format only) |
| `reference_text` | The exact words spoken in the sample |
| `consent` | Must be `own_or_authorized_voice` to send a sample |
| `api_key_env` | Variable holding the server key, if it needs one |
| `timeout` | 1–30 seconds, default 15 |

A loopback `base_url` is local processing and also works for mobile calls. Any other host needs `"profile": "hybrid"` and cloud permission, plus `"send_reference_off_device": true` before your voice sample leaves the computer. HTTPS is required off loopback; `"allow_insecure_lan": true` permits plain HTTP to a private IP address, which anyone on that network can read. Redirects are refused, there is no fallback to a local voice, and strict network isolation cannot use a speech server.

To serve voice cloning with Gufo on this computer (Qwen3-TTS Base checkpoint):

```bash
gufo serve --host 127.0.0.1 --port 8084 tts --model /path/to/qwen3-tts
```

## Privacy and limitations
Local mode requests local models only, does not automatically download models, and does not intentionally send audio to the internet. This does not constitute OS-enforced offline isolation; dependency code must be trusted, and egress sandboxing is still an open task. The call application itself sends audio to its service. Audio recording requires separate consent; persistent transcript history is disabled unless explicitly enabled, then encrypted locally with retention. Captions are visible only when requested, but terminals/GUI can be captured by other software. GUI output is held in memory; clear it when done. Linux sound server routing can change asynchronously as explained in docs/linux-audio.md. See [hardware acceptance](hardware-validation.md) for physical routing checks and [Linux isolation](../voxbridge/offline.py) for the optional network namespace launcher.

References:
- https://github.com/SYSTRAN/faster-whisper
- https://opennmt.net/CTranslate2/guides/opus_mt.html
- https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/API_PYTHON.md
- https://github.com/anomalyco/hex/blob/dev/docs/streams.md
- https://github.com/idiap/neuphonic/neutts

### Explicit model bundle installer
For easier initial setup, use the separate download command (requires Internet and sufficient disk/RAM):
```sh
pip install --require-hashes -r locks/local.txt -r locks/model-install.txt
python scripts/install_models.py --download
python scripts/install_models.py --verify
python scripts/model_smoke.py
```
Then use configs/installed.example.json. The installer resolves and records upstream commit SHAs, uses official OPUS-MT Marian NPZ archives rather than PyTorch pickle weights, and records SHA-256 checksums for the installed bundle. The manifest also records license provenance: LICENSE/model-card artifacts with their upstream URLs, hash-verified and required to cover every staged model component; verification fails closed otherwise. Bundles installed before this check must be reinstalled to pass verification. Existing model folders are not overwritten. The verification manifest establishes local consistency, not an independently signed upstream trust guarantee. The optional GitHub workflow "Real local model integration" executes this smoke test with synthetic audio; it runs for relevant provider/installer changes in PRs and can also be dispatched explicitly; it downloads model files and dependencies without user audio. Neither download nor the genuine model smoke test could be executed in this restricted environment.

### Strict network namespace mode (Linux)
For local in-process models, an optional Bubblewrap launcher creates an isolated network namespace before the application starts; it fails closed if the OS does not permit the namespace. Install the system bubblewrap package and run:
```sh
python3 -m voxbridge.offline --config configs/installed.example.json live -- --mic MIC_ID --headphones SINK_ID --my-language es --their-language en --out-mode translate --in-mode captions --confirm-processed-audio --confirm-original-audio --show-captions
```
For a simple test, replace the action with `speak` and use configs/flite-en.json plus `-- --text "Hello" --target en --output spoken.wav`. Hex's host loopback server and hybrid/cloud profiles are deliberately rejected by this launcher. Existing filesystem rights and Unix audio sockets are retained. The namespace blocks direct network access, but not intentional forwarding to a call service or indirect connections through preexisting local Unix socket services. This is not a full filesystem sandbox. Namespace setup was blocked by the current environment; test the launcher on the target Linux host before using it.

En resumen: el aislamiento es **solo de red**. No oculta archivos, dispositivos ni otros procesos, así que no debe presentarse como un sandbox completo. La interfaz lo indica junto al ajuste y en el estado de privacidad.

## VoxBridge Studio (modern local interface)

Studio is available in Spanish and English. It follows the browser's language; choose
one under **Configuración → Apariencia → Idioma de la interfaz** (**Settings →
Appearance → Interface language**). Transcripts and what you type are never
translated. The mobile apps and the command line are not covered.

The page and `ui/app.js` are written in Spanish; `ui/i18n.js` holds the English text.
Add an entry there with every new message (`{}` stands for a run-time value);
`tests/test_ui_i18n.py` checks the page and server messages.

```sh
python -m voxbridge.studio
```

The app opens your default browser to a randomly assigned loopback port;
it has no public server, external assets or analytics. Select your installed
model profile in Configuración, detect or enter device IDs, choose both
languages and routes, explicitly authorize original audio when using captions,
and start the session. The activity panel prints the actual virtual devices
to select in your meeting app. Studio receives structured bilingual captions
from the actual live worker and shows its measured processing delay in the
internal events. Clearing removes the current in-memory log; exporting
caption text is explicit and creates a local browser download. Audio is never
recorded; transcript history stays off unless explicitly enabled and, when
enabled, is encrypted locally with retention (see the meeting history
section above). Closing the terminal stops the child;
loss of the Studio status connection for 30 seconds stops live capture.
Do not share the launch URL: it contains an ephemeral local authorization token.

The web interface adapts its layout to small screens, but does not support
remote access or mobile call audio interception. Windows and macOS require
independent virtual audio cables; see docs/windows-audio.md and
docs/macos-audio.md. Linux creates its own virtual endpoint pair.

No actual browser/GUI rendering was possible in the restricted build
environment. The HTTP API, authorization, command construction and routing
contracts are regression tested. The visual preview is a design rendition,
not a captured screenshot.

### Servidor local (Configuración)

The **Servidor local** card in Configuración shows the live Studio server:
its loopback address, when it started, and how to relaunch it (`./VoxBridge.sh`
or `python -m voxbridge.studio`). **Copiar enlace de acceso** copies the full
URL including the ephemeral local token; it never leaves this machine and must
not be shared. The same card manages the optional mobile-call server
(`voxbridge.signaling`):

* When the signaling package is missing the card offers an install button
  (PyPI with hash verification); nothing needs to be typed in a terminal.
* **Iniciar servidor de llamadas** starts it on this machine with a private,
  owner-only admin token (`signaling-admin.token`, generated per run and
  deleted when the server stops or Studio exits). Choose the port and an
  optional local profile for private inference; hybrid cloud profiles are
  rejected.
* Binding outside loopback requires an explicit consent checkbox. Studio then
  generates (or reuses) a private local CA under `certs/` and signs a leaf for
  the chosen IPv4; the private key stays on the PC. Verify the public CA through a trusted channel. The Android app requires a system-trusted certificate. For a verified local CA, use a browser that trusts it. See [pairing](mobile-pairing.md). The mobile URL (`https://address:port/mobile/`) is
  shown while it runs. If the certificate library is missing, the card offers
  an install button for `locks/cert.txt`. Bring-your-own TLS files remain
  available for automation through the signaling CLI.
* **Crear sala de llamada** creates the room against the running server and
  shows the room id plus the caller and callee invitations with copy buttons;
  the admin token never appears in the interface. The CLI remains available
  for automation (`scripts/create_mobile_room.py`).
* If the child exits on its own (for example a port already in use), the card
  shows the captured error instead of a phantom server.

### Crear el modelo fonético ONNX

**Comparar grabaciones** necesita una carpeta con `phonemes.onnx`, `vocab.json`
y un `manifest.json` con hashes y licencias. No sirve una carpeta cualquiera
(error «Missing or oversized model manifest»). Para crearla:

1. En **Practicar pronunciación**, abre «¿No tienes un modelo fonético?».
2. Pulsa **1. Instalar herramientas de conversión** (torch, transformers, onnx;
   paquete pesado, solo hace falta para crear el modelo).
3. Pulsa **2. Crear modelo fonético**, acepta la licencia y espera. Descarga
   `facebook/wav2vec2-lv-60-espeak-cv-ft`, lo exporta a ONNX, escribe el
   manifiesto y lo prueba con el cargador real. Al terminar rellena la carpeta
   `models/phoneme` por ti.

Por terminal: `python scripts/create_phoneme_model.py --consent`. Con
`--source <carpeta>` conviertes un checkpoint wav2vec2 CTC tuyo (necesita
`vocab.json` con `<pad>` y un LICENSE o README.md). El commit descargado queda
registrado en el manifiesto. Nunca sobrescribe un destino existente.

### Elegir archivos y carpetas en Studio

En **Práctica**, pulsa **Explorar** junto al modelo fonético para elegir una
carpeta y junto a cada grabación para elegir un audio. En **Hex** selecciona
el audio de la reunión. En **Model Studio → Descargas locales**, elige una
carpeta con manifest.json y confirma el componente con **Importar**. Puedes
escribir o pegar rutas en todos estos campos. Cancelar mantiene el valor anterior.

El diálogo se abre en el escritorio que ejecuta Studio. Solo se devuelve la
ruta elegida al navegador local. En Linux se usa Zenity, KDialog o Tk. En
macOS se usa el selector del sistema y en Windows se usa Tk. Sin entorno
gráfico, escribe la ruta manualmente. Reinicia Studio después de actualizar.
**Archivos de audio** conserva la selección del navegador y el arrastre para
la vista previa. El navegador gestiona el destino de las descargas WAV.

### Pronunciation practice without a downloaded AI model (Linux)

Open Studio's **Practicar pronunciación** screen and select the `flite-en`
profile. With FFmpeg built with Flite, enter an English phrase; the local
backend returns a WAV that can be played directly in the browser. Text is
passed via stdin, not command-line arguments, and no persistent WAV is
created by the backend. Installed Piper/authorized NeuTTS profiles can be
selected for other supported voices. This is pronunciation reference
synthesis, not scoring or phoneme-level error detection.

## Production hardening and installation

See [production-readiness.md](production-readiness.md) for the source
installer, optional native acoustic echo cancellation, phoneme comparison,
encrypted voice enrollment, benchmarks and actual host acceptance commands.


### Actividad y diagnóstico

Expand **Actividad y diagnóstico** to see real session state, model initialization,
audio routing and runtime events, with local time, severity and component.
The latest measured inference segment shows recognition, translation, speech
synthesis, queue wait and latency measured from segment end (not complete media
playback latency). A dash indicates missing measurement, not zero processing time.
Filter by severity or search event text. Copying is explicit and excludes
caption events and raw file/Hex transcription output; live adapter diagnostics
may still include local device identifiers or paths, so review before sharing.
**Limpiar diagnóstico** removes only log and metric events. Clearing the
transcript removes only captions. Both stay in bounded session memory.


### Consent before processing

Studio opens a themed, keyboard-accessible confirmation dialog before a live
session. It lists selected languages, routes and physical endpoints and
requires explicit consent before sending the start request. Content mode
does not request microphone access; a hybrid configuration additionally
requires explicit confirmation of external processing. Cancel, close or Escape
leave the session inactive. The transcript export and hybrid file processing
also use the same confirmation dialog.


The conversation and content modes are presented as selectable cards. The
physical microphone and headphone pickers show device names and status inside
the selected card, with keyboard-accessible lists (arrow keys, Enter and Escape).

During an active session, **Escape** stops capture immediately — the same
action as the ■ Detener button, and both buttons advertise the shortcut. The
shortcut stands down while a dialog, a device list or a text field has focus.

### External processing (cloud)

Hybrid profiles can send speech or text to an external provider instead of the
local models. It is always explicit and never silent:

* Opt in with the "Autorizar procesamiento externo para perfil híbrido"
  checkbox in Configuración (or `--allow-cloud` on the CLI); the per-session
  confirmation dialog repeats the choice.
* Choose the provider in Configuración → "Proveedor de procesamiento externo":
  OpenAI, OpenAI-compatible (your own gateway; the base URL must be HTTPS or
  loopback), Anthropic or Google Gemini. The model fields set the
  transcription and translation models per provider.
* API keys live in the OS keyring (Guardar clave / Quitar clave) or fall back
  to the provider environment variable (`OPENAI_API_KEY`,
  `VOXBRIDGE_CLOUD_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`). Keys are
  never written to config files and never returned by the Studio API. A saved
  key belongs to the endpoint it was saved for: after changing the base URL,
  save it again. A vendor variable is only sent to that vendor; a custom
  gateway uses `VOXBRIDGE_CLOUD_API_KEY`. Redirects are refused.
* Anthropic does not expose audio transcription: enabling cloud ASR with
  Anthropic fails closed at startup. Keep transcription local in that case.
* There is no silent fallback to local or to another provider: a provider
  error ends the phrase visibly, and local processing never connects to these
  endpoints (contract tests in `tests/test_egress_contracts.py`).

### Model Studio

* Elige llamadas, contenido o archivos. Elige por separado transcripción,
  traducción y voz. La clonación reemplaza la voz y sigue exigiendo
  un perfil NeuTTS autorizado. El selector de Configuración restablece las
  tres etapas juntas para el modo activo.
* Rápido, equilibrado y calidad ajustan la búsqueda de Whisper y OPUS-MT
  a 1/1, 1/2 y 4/4 candidatos respectivamente. Elige claro, oscuro o sistema
  en la cabecera. Los permisos de nube y grabación no se guardan.
* En **Descargas locales** puedes instalar Whisper Tiny, Base o Small, cada dirección
  OPUS-MT o cada voz Piper. La conversión de OPUS a INT8 se ejecuta tras
  validar la descarga. Si se corta, vuelve a pulsar Descargar. Se pide
  reanudar al servidor de OPUS y se utiliza la caché de Hugging Face.
  La instalación desde código requiere las dependencias de
  locks/local.txt y locks/model-install.txt en Python 3.11/3.12.
* Para importar desde otro equipo indica la carpeta de un paquete VoxBridge
  de confianza con manifest.json y elige Importar para cada componente.
  Los hashes detectan cambios pero no autentican al autor del paquete.
  Actualizar manifiesto añade los registros de licencia a paquetes antiguos
  después de comprobar los hashes. Conserva una copia antes de eliminar modelos.
* La instalación inicial incluye Base. Tiny y Small son opcionales. En
  **Biblioteca de modelos**, elige Transcripción y pulsa el modelo instalado
  para activarlo en el destino de **Configuración activa**. Si falta, la
  tarjeta te lleva a Descargar. Activar otro tamaño conserva traducción y voz.
  Los datos de RAM y disco indican capacidad total y espacio libre cuando
  el sistema los proporciona.
* Verificar comprueba los archivos registrados. **Probar configuración**
  utiliza la combinación seleccionada de Whisper, OPUS-MT y Piper, una frase
  sintética y el ajuste de rendimiento elegido. Muestra los tiempos de carga
  y de cada dirección. Solo coincide con los mismos motores y rendimiento.
  La prueba se desactiva con Hex, NeuTTS, nube y aislamiento de red estricto.
  No mide la calidad de la traducción ni utiliza el micrófono. Durante una
  operación no se puede iniciar una sesión. El procesamiento de Hex depende
  del modelo activo en la aplicación Hex y de su API local de streaming.
