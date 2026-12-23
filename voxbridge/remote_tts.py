"""Speech synthesis on an HTTP server, optionally cloning an authorized voice.

Two wire formats over ``POST {base_url}/audio/speech``:

``openai``  model, input, voice: any OpenAI-compatible server.
``gufo``    the same plus language and, for voice cloning, ``reference_audio``
            (base64 WAV) with its transcript in ``reference_text``.

A loopback endpoint is local processing. Anything else is external: it needs a
hybrid profile with cloud permission, and sending the reference voice there
needs its own explicit flag. Redirects are never followed.
"""
import base64
import http.client
import io
import ipaddress
import json
import os
from urllib.parse import urlsplit
import urllib.error
import urllib.request
import wave

from .providers import (ProviderError, TemporaryProviderError, temporary_status, text_limit,
                        local_path, resample, speed_audio, valid_rate, url_origin,
                        vendor_env_allowed, _NoRedirect)

FORMATS = ("openai", "gufo")
LANGUAGES = {"en": "english", "es": "spanish"}
MAX_REFERENCE = 8 * 1024**2
MAX_RESPONSE = 16 * 1024**2
DEFAULT_TIMEOUT = 15
MAX_TIMEOUT = 30  # below the live worker's stall limit


def is_loopback(url):
    host = urlsplit(str(url)).hostname
    try:
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def is_external(voice):
    """True when synthesis text would leave this computer."""
    return voice.get("provider") == "remote" and not is_loopback(voice.get("base_url", ""))


def check_url(voice):
    """Return the normalized base URL, or fail closed."""
    url = str(voice.get("base_url", "")).strip().rstrip("/")
    try:
        parts = urlsplit(url)
        parts.port
        if not parts.hostname or parts.username is not None or parts.query or parts.fragment:
            raise ValueError
    except ValueError:
        raise ProviderError("Voz remota: base_url no válida") from None
    if parts.scheme == "https" or (parts.scheme == "http" and is_loopback(url)):
        return url
    if parts.scheme == "http" and voice.get("allow_insecure_lan") is True:
        try:
            if ipaddress.ip_address(parts.hostname).is_private:
                return url
        except ValueError:
            pass
    raise ProviderError("Voz remota: usa HTTPS, loopback, o una IP privada con allow_insecure_lan")


def voice_problem(voice, base):
    """Reason this voice cannot run, checked without contacting the server."""
    try:
        url = check_url(voice)
        kind = voice.get("format", "openai")
        if kind not in FORMATS:
            return "Voz remota: format debe ser " + " o ".join(FORMATS)
        if not isinstance(voice.get("model"), str) or not voice["model"]:
            return "Voz remota: falta model"
        reference = voice.get("reference_wav") or voice.get("reference_vault")
        if not reference:
            return "" if voice.get("voice") else "Voz remota: falta voice o una muestra de referencia"
        if kind != "gufo":
            return "Voz remota: la muestra de referencia requiere format gufo"
        if voice.get("consent") != "own_or_authorized_voice":
            return "Voz remota: la muestra requiere consentimiento explícito"
        if not isinstance(voice.get("reference_text"), str) or not voice["reference_text"].strip():
            return "Voz remota: falta reference_text (lo que se dice en la muestra)"
        if not is_loopback(url) and voice.get("send_reference_off_device") is not True:
            return "Voz remota: enviar tu voz fuera del equipo requiere send_reference_off_device"
        if not (base / str(reference)).is_file():
            return "Voz remota: falta la muestra de voz"
    except ProviderError as exc:
        return str(exc)
    return ""


class RemoteVoice:
    streams_audio = False  # one WAV per phrase

    def __init__(self, cfg, base, rate=1.0):
        problem = voice_problem(cfg, base)
        if problem:
            raise ProviderError(problem)
        self.rate = valid_rate(rate)
        self.base_url = check_url(cfg)
        self.external = not is_loopback(self.base_url)
        self.format = cfg.get("format", "openai")
        self.model = cfg["model"]
        self.voice = cfg.get("voice")
        self.timeout = cfg.get("timeout", DEFAULT_TIMEOUT)
        if not isinstance(self.timeout, (int, float)) or not 1 <= self.timeout <= MAX_TIMEOUT:
            raise ProviderError("Voz remota: timeout debe estar entre 1 y %d segundos" % MAX_TIMEOUT)
        self.key = None
        env = cfg.get("api_key_env")
        if env:
            if not vendor_env_allowed(env, self.base_url):
                raise ProviderError("Voz remota: " + env + " solo puede enviarse a su proveedor")
            self.key = os.environ.get(env)
            if not self.key:
                raise ProviderError("Voz remota: falta la variable " + env)
        self.reference = None
        if cfg.get("reference_wav") or cfg.get("reference_vault"):
            self.reference = self._reference(cfg, base)
            self.reference_text = cfg["reference_text"].strip()
        handlers = [_NoRedirect()]
        if urlsplit(self.base_url).scheme == "http":
            handlers.append(urllib.request.ProxyHandler({}))  # never hand local audio to a proxy
        self.opener = urllib.request.build_opener(*handlers)
        self.origin = url_origin(self.base_url)

    def _reference(self, cfg, base):
        if cfg.get("reference_vault"):
            from .voice_vault import keyring_secret, unseal
            path = local_path(cfg["reference_vault"], base)
            if path.stat().st_size > MAX_REFERENCE:
                raise ProviderError("Voz remota: muestra demasiado grande")
            return unseal(path.read_bytes(), keyring_secret(cfg["keyring_profile"]))
        path = local_path(cfg["reference_wav"], base)
        if path.stat().st_size > MAX_REFERENCE:
            raise ProviderError("Voz remota: muestra demasiado grande")
        data = path.read_bytes()
        if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
            raise ProviderError("Voz remota: la muestra no es un WAV")
        return data

    def _payload(self, text, language):
        payload = {"model": self.model, "input": text, "response_format": "wav"}
        if self.voice:
            payload["voice"] = self.voice
        if self.format == "gufo":
            payload["language"] = LANGUAGES[language]
            if self.reference:
                payload["reference_audio"] = base64.b64encode(self.reference).decode("ascii")
                payload["reference_text"] = self.reference_text
        return payload

    def speak(self, text, language):
        if language not in LANGUAGES:
            raise ProviderError("Voz remota: idioma no admitido")
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = "Bearer " + self.key
        request = urllib.request.Request(
            self.base_url + "/audio/speech",
            data=json.dumps(self._payload(text_limit(text), language)).encode("utf-8"),
            headers=headers, method="POST")
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                body = response.read(MAX_RESPONSE + 1)
        except urllib.error.HTTPError as exc:
            exc.close()
            error = TemporaryProviderError if temporary_status(exc.code) else ProviderError
            raise error("El servidor de voz respondió HTTP %d" % exc.code) from None
        except (OSError, http.client.HTTPException):
            raise TemporaryProviderError("Sin conexión con el servidor de voz") from None
        if len(body) > MAX_RESPONSE:
            raise ProviderError("Audio demasiado grande del servidor de voz")
        try:
            with wave.open(io.BytesIO(body)) as audio:
                if audio.getnchannels() != 1 or audio.getsampwidth() != 2:
                    raise ProviderError("El servidor de voz debe devolver WAV PCM16 mono")
                rate = audio.getframerate()
                pcm = audio.readframes(audio.getnframes())
        except (wave.Error, EOFError):
            raise ProviderError("El servidor de voz no devolvió un WAV válido") from None
        return speed_audio(resample(pcm, rate), self.rate)

    def speak_stream(self, text, language):
        yield self.speak(text, language)
