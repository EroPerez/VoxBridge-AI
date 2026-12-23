"""One server that does the whole flow: speech in, translated speech out.

Wire format ``gufo-s2st`` (the Gufo SeamlessM4T ``seamless_server``):

``POST {base_url}/v1/audio/speech-to-speech?language=spa&speaker=0``  WAV in,
WAV out, translated text URL-escaped in ``X-Text``.
``POST {base_url}/v1/audio/translations?language=spa``  WAV in, ``{"text"}`` out.

The language parameter is the output one; the model finds the spoken one. The
same network rules as the speech server apply.
"""
import http.client
import io
import json
import os
from urllib.parse import unquote, urlencode, urlsplit
import urllib.error
import urllib.request
import wave

from .providers import (ProviderError, TemporaryProviderError, temporary_status, wav_bytes,
                        resample, speed_audio, valid_rate, vendor_env_allowed, MAX_TEXT,
                        _NoRedirect)
from .remote_tts import check_url, is_loopback, DEFAULT_TIMEOUT, MAX_TIMEOUT, MAX_RESPONSE

FORMATS = ("gufo-s2st",)
LANGUAGES = {"en": "eng", "es": "spa"}
MAX_SPEAKER = 199


def is_external_s2s(spec):
    return bool(spec) and not is_loopback(spec.get("base_url", ""))


def s2s_problem(spec):
    """Reason this server cannot be used, checked without contacting it."""
    if not isinstance(spec, dict):
        return "Voz a voz: configuración no válida"
    try:
        check_url(spec)
    except ProviderError as exc:
        return str(exc).replace("Voz remota", "Voz a voz")
    if spec.get("format", "gufo-s2st") not in FORMATS:
        return "Voz a voz: format debe ser " + " o ".join(FORMATS)
    speaker = spec.get("speaker", 0)
    if type(speaker) is not int or not 0 <= speaker <= MAX_SPEAKER:
        return "Voz a voz: speaker debe estar entre 0 y %d" % MAX_SPEAKER
    timeout = spec.get("timeout", DEFAULT_TIMEOUT)
    if type(timeout) not in (int, float) or not 1 <= timeout <= MAX_TIMEOUT:
        return "Voz a voz: timeout debe estar entre 1 y %d segundos" % MAX_TIMEOUT
    return ""


class SpeechServer:
    def __init__(self, spec, rate=1.0):
        problem = s2s_problem(spec)
        if problem:
            raise ProviderError(problem)
        self.rate = valid_rate(rate)
        self.base_url = check_url(spec)
        self.external = not is_loopback(self.base_url)
        self.speaker = spec.get("speaker", 0)
        self.timeout = spec.get("timeout", DEFAULT_TIMEOUT)
        self.key = None
        env = spec.get("api_key_env")
        if env:
            if not vendor_env_allowed(env, self.base_url):
                raise ProviderError("Voz a voz: " + env + " solo puede enviarse a su proveedor")
            self.key = os.environ.get(env)
            if not self.key:
                raise ProviderError("Voz a voz: falta la variable " + env)
        handlers = [_NoRedirect()]
        if urlsplit(self.base_url).scheme == "http":
            handlers.append(urllib.request.ProxyHandler({}))
        self.opener = urllib.request.build_opener(*handlers)

    def _post(self, path, query, pcm, language):
        if language not in LANGUAGES:
            raise ProviderError("Voz a voz: idioma no admitido")
        headers = {"Content-Type": "audio/wav"}
        if self.key:
            headers["Authorization"] = "Bearer " + self.key
        query = dict(language=LANGUAGES[language], **query)
        request = urllib.request.Request(self.base_url + path + "?" + urlencode(query),
                                         data=wav_bytes(pcm), headers=headers, method="POST")
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                body = response.read(MAX_RESPONSE + 1)
                text = response.headers.get("X-Text", "")
        except urllib.error.HTTPError as exc:
            exc.close()
            error = TemporaryProviderError if temporary_status(exc.code) else ProviderError
            raise error("El servidor de voz a voz respondió HTTP %d" % exc.code) from None
        except (OSError, http.client.HTTPException):
            raise TemporaryProviderError("Sin conexión con el servidor de voz a voz") from None
        if len(body) > MAX_RESPONSE:
            raise ProviderError("Respuesta demasiado grande del servidor de voz a voz")
        return body, text

    def translate_text(self, pcm, language):
        body, _ = self._post("/v1/audio/translations", {}, pcm, language)
        try:
            text = json.loads(body.decode("utf-8"))["text"]
            if not isinstance(text, str):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise ProviderError("Respuesta no válida del servidor de voz a voz") from None
        return text.strip()[:MAX_TEXT]

    def translate_speech(self, pcm, language):
        """Return (translated text, 16 kHz PCM)."""
        body, header = self._post("/v1/audio/speech-to-speech", {"speaker": self.speaker}, pcm, language)
        try:
            with wave.open(io.BytesIO(body)) as audio:
                if audio.getnchannels() != 1 or audio.getsampwidth() != 2:
                    raise ProviderError("El servidor de voz a voz debe devolver WAV PCM16 mono")
                rate = audio.getframerate()
                data = audio.readframes(audio.getnframes())
        except (wave.Error, EOFError):
            raise ProviderError("El servidor de voz a voz no devolvió un WAV válido") from None
        text = unquote(header).strip()[:MAX_TEXT]
        if not data:
            return text, b""
        return text, speed_audio(resample(data, rate), self.rate)
