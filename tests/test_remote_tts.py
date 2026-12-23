import asyncio
"""Remote speech synthesis and mobile worker recovery, against local fakes only."""
import base64
import io
import json
import tempfile
import threading
import time
import unittest
from voxbridge.mobile_inference import MobileInference
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil

from voxbridge import mobile_inference
from voxbridge.pipeline import Route
from voxbridge.providers import ProviderError, TemporaryProviderError, load_providers
from voxbridge.remote_tts import RemoteVoice, check_url, voice_problem


def wav(rate=24000, seconds=0.5):
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(b"\x00\x10" * int(rate * seconds))
    return output.getvalue()


class Server:
    def __init__(self, test, status=200, body=None):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                data = self.rfile.read(int(self.headers["Content-Length"]))
                outer.requests.append((self.path, json.loads(data)))
                payload = wav() if body is None else body
                self.send_response(status)
                self.send_header("Location", "/stolen")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        test.addCleanup(server.server_close)
        test.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d/v1" % server.server_port


class RemoteConfigTest(unittest.TestCase):
    def test_url_rules(self):
        for good in ("https://tts.example/v1", "http://127.0.0.1:8085/v1"):
            self.assertEqual(check_url({"base_url": good}), good)
        self.assertTrue(check_url({"base_url": "http://192.168.1.5/v1", "allow_insecure_lan": True}))
        for bad in ({"base_url": "http://192.168.1.5/v1"},
                    {"base_url": "http://8.8.8.8/v1", "allow_insecure_lan": True},
                    {"base_url": "http://tts.example/v1", "allow_insecure_lan": True},
                    {"base_url": "https://user@tts.example/v1"}, {"base_url": ""}):
            with self.subTest(bad=bad), self.assertRaises(ProviderError):
                check_url(bad)

    def test_reference_voice_needs_consent_transcript_and_off_device_permission(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "me.wav").write_bytes(wav())
            voice = {"provider": "remote", "format": "gufo", "base_url": "https://tts.example/v1", "model": "m",
                     "reference_wav": "me.wav", "reference_text": "hi", "consent": "own_or_authorized_voice"}
            self.assertIn("send_reference_off_device", voice_problem(voice, Path(tmp)))
            self.assertEqual(voice_problem({**voice, "send_reference_off_device": True}, Path(tmp)), "")
            local = {**voice, "base_url": "http://127.0.0.1:1/v1"}
            self.assertEqual(voice_problem(local, Path(tmp)), "")
            for bad in ({"consent": "no"}, {"reference_text": " "}, {"format": "openai"}):
                with self.subTest(bad=bad):
                    self.assertTrue(voice_problem({**local, **bad}, Path(tmp)))

    def test_vendor_key_never_reaches_another_server(self):
        with self.assertRaisesRegex(ProviderError, "OPENAI_API_KEY"):
            RemoteVoice({"base_url": "https://tts.example/v1", "model": "m", "voice": "v",
                         "api_key_env": "OPENAI_API_KEY"}, Path("."))

    def test_external_voice_requires_hybrid_profile_and_permission(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp, "c.json")
            tts = {"provider": "remote", "base_url": "https://tts.example/v1", "model": "m", "voice": "v"}
            config.write_text(json.dumps({"profile": "local", "tts": tts}))
            with self.assertRaisesRegex(ProviderError, "híbrido"):
                load_providers(config, False, ("tts",))
            config.write_text(json.dumps({"profile": "hybrid", "tts": tts}))
            with self.assertRaisesRegex(ProviderError, "allow-cloud"):
                load_providers(config, False, ("tts",))
            self.assertTrue(load_providers(config, True, ("tts",)).tts.external)


@unittest.skipUnless(shutil.which("ffmpeg"), "requires FFmpeg")
class RemoteSynthesisTest(unittest.TestCase):
    def test_gufo_sends_reference_and_resamples(self):
        server = Server(self)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "me.wav").write_bytes(wav())
            voice = RemoteVoice({"format": "gufo", "base_url": server.url, "model": "m", "reference_wav": "me.wav",
                                 "reference_text": "hi", "consent": "own_or_authorized_voice"}, Path(tmp))
            audio = voice.speak("Hola", "es")
        self.assertAlmostEqual(len(audio), 16000, delta=200)
        path, payload = server.requests[0]
        self.assertEqual(path, "/v1/audio/speech")
        self.assertEqual((payload["language"], payload["reference_text"]), ("spanish", "hi"))
        self.assertEqual(base64.b64decode(payload["reference_audio"]), wav())

    def test_openai_shape_is_minimal(self):
        server = Server(self)
        RemoteVoice({"base_url": server.url, "model": "m", "voice": "v"}, Path(".")).speak("Hi", "en")
        self.assertEqual(server.requests[0][1],
                         {"model": "m", "input": "Hi", "voice": "v", "response_format": "wav"})

    def test_failures_are_classified_and_redirects_refused(self):
        for status, error in ((503, TemporaryProviderError), (400, ProviderError), (307, ProviderError)):
            server = Server(self, status=status, body=b"")
            voice = RemoteVoice({"base_url": server.url, "model": "m", "voice": "v"}, Path("."))
            with self.subTest(status=status), self.assertRaisesRegex(error, str(status)):
                voice.speak("Hi", "en")
            self.assertEqual(len(server.requests), 1)
        server = Server(self, body=b"not audio")
        with self.assertRaisesRegex(ProviderError, "WAV"):
            RemoteVoice({"base_url": server.url, "model": "m", "voice": "v"}, Path(".")).speak("Hi", "en")


class MobileRecoveryTest(unittest.IsolatedAsyncioTestCase):
    async def test_worker_survives_a_bad_phrase_and_restarts_when_it_dies(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp, "c.json")
            config.write_text(json.dumps({"profile": "local"}))
            service = mobile_inference.MobileInference.__new__(mobile_inference.MobileInference)
            spawned = []

            class Queue:
                def __init__(self, replies):
                    self.replies = replies

                def put(self, *_, **__):
                    pass

                def get(self, **_):
                    return self.replies.pop(0)

                def cancel_join_thread(self):
                    pass

                def close(self):
                    pass

            replies = [[("failed",), ("result", 1), ("error",)], [("result", 2)]]

            def spawn():
                spawned.append(1)
                service.requests = Queue([])
                service.results = Queue(replies.pop(0))

            service._spawn = spawn
            mobile_inference.MobileInference.__init__(service, config)
            self.addCleanup(service.close)
            route = Route("es", "en", "captions")
            with self.assertRaises(mobile_inference.PhraseError):
                await service.run(route, b"")
            self.assertEqual(await service.run(route, b""), 1)
            with self.assertRaises(RuntimeError):
                await service.run(route, b"")
            end = time.monotonic() + 5
            while service.restarting and time.monotonic() < end:
                time.sleep(0.05)
            self.assertEqual(await service.run(route, b""), 2)
            self.assertEqual(len(spawned), 2)


class MobileAdmissionTest(unittest.TestCase):
    def test_slots_are_held_until_late_jobs_settle(self):
        release = threading.Event()
        inference = MobileInference(providers=object(), deadline=0.2)
        started = []

        def slow(route, pcm):
            started.append(pcm)
            release.wait(5)

        inference._infer = slow

        async def scenario():
            first = await asyncio.gather(inference.run(None, 1), inference.run(None, 2),
                                         return_exceptions=True)
            self.assertTrue(all(isinstance(e, TimeoutError) or isinstance(e, asyncio.TimeoutError) for e in first))
            # The running job keeps its slot; the queued one was cancelled.
            self.assertEqual((inference.active, started), (1, [1]))
            release.set()
            await asyncio.sleep(0.2)
            self.assertEqual(inference.active, 0)

        try:
            asyncio.run(scenario())
        finally:
            release.set()
            inference.close()

if __name__ == "__main__":
    unittest.main()
