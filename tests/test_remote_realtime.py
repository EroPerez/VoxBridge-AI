import base64
import hashlib
import importlib.util
import json
import re
import socket
import threading
import time
import unittest
from unittest.mock import patch

from voxbridge import remote_realtime
from voxbridge.pipeline import Route, process
from voxbridge.providers import ProviderError, Providers, TemporaryProviderError
from voxbridge.remote_s2s import SpeechServer

HAS_WEBSOCKETS = importlib.util.find_spec("websockets") is not None
TRANSCRIPT = "conversation.item.input_audio_transcription.completed"


@unittest.skipUnless(HAS_WEBSOCKETS, "optional websockets package not installed")
class RealtimeInterpreterTests(unittest.TestCase):
    """A scripted server speaking the events of huggingface/speech-to-speech."""

    def setUp(self):
        from websockets.sync.server import serve
        self.sent, self.connections, self.busy = [], 0, 0
        self.transcript, self.status = "hola a todos", "completed"
        self.turns = self.silent = False
        self.server = serve(self.session, "127.0.0.1", 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.url = "http://127.0.0.1:%d" % self.server.socket.getsockname()[1]
        patcher = patch.multiple(remote_realtime, SETTLE_SECONDS=0.05, NO_SPEECH_SECONDS=0.3)
        patcher.start()
        self.addCleanup(patcher.stop)

    def session(self, ws):
        from websockets.exceptions import ConnectionClosed
        try:
            self.script(ws)
        except ConnectionClosed:
            pass  # the client gave up on purpose (failed response)

    def script(self, ws):
        def send(type, **fields):
            ws.send(json.dumps({"type": type, **fields}))
        self.connections += 1
        if self.connections <= self.busy:
            send("error", error={"type": "session_limit_reached"})
            return
        if self.silent:
            for _ in ws:  # never grants the session
                pass
            return
        send("session.created", session={})
        heard = False
        for message in ws:
            event = json.loads(message)
            if event["type"] != "input_audio_buffer.append":
                self.sent.append(event)
            elif not heard and self.turns:
                heard = True
                for item in ("a", "b"):
                    send("input_audio_buffer.speech_started", item_id=item)
                send(TRANSCRIPT, item_id="b", transcript="segundo")
                send(TRANSCRIPT, item_id="a", transcript="primero")
            elif not heard and self.transcript is not None:
                heard = True
                send("input_audio_buffer.speech_started", item_id="a")
                send(TRANSCRIPT, item_id="a", transcript=self.transcript)
            if event["type"] != "response.create":
                continue
            if event["response"]["output_modalities"] == ["audio"]:
                send("response.output_audio.delta", delta=base64.b64encode(b"\1\0" * 160).decode())
                send("response.output_audio_transcript.delta", delta="hello everyone")
            else:
                send("response.output_text.delta", delta="hello everyone")
            send("response.done", response={"status": self.status})

    def providers(self, **spec):
        return Providers(s2s=SpeechServer({"base_url": self.url, "format": "openai-realtime",
                                           "timeout": 5, **spec}))

    def run_route(self, mode="translate", target="en"):
        return process(self.providers(), b"\0\0" * 1600, Route("es", target, mode))

    def test_phrase_is_translated_without_history(self):
        original, translated, audio = self.run_route()
        self.assertEqual((original, translated, len(audio)), ("hola a todos", "hello everyone", 320))
        setup, request = self.sent
        self.assertIs(setup["session"]["audio"]["input"]["turn_detection"]["create_response"], False)
        response = request["response"]
        self.assertEqual(response["conversation"], "none")
        self.assertEqual([item["content"][0]["text"] for item in response["input"]], ["hola a todos"])
        self.assertIn("from Spanish to English", response["instructions"])

    def test_turns_are_joined_in_the_order_they_were_spoken(self):
        self.turns = True
        self.assertEqual(self.run_route()[0], "primero segundo")

    def test_uppercase_scheme(self):
        self.url = self.url.replace("http", "HTTP")
        self.assertEqual(self.run_route()[1], "hello everyone")

    def test_a_server_that_stops_reading_does_not_outlive_the_timeout(self):
        listener = socket.create_server(("127.0.0.1", 0))
        release = threading.Event()
        self.addCleanup(listener.close)
        self.addCleanup(release.set)

        def accept_and_stall():
            peer, _ = listener.accept()
            with peer:
                request = b""
                while b"\r\n\r\n" not in request:
                    request += peer.recv(4096)
                key = re.search(rb"(?i)sec-websocket-key: *(\S+)", request).group(1)
                accept = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
                greeting = b'{"type":"session.created"}'
                peer.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                             b"Connection: Upgrade\r\nSec-WebSocket-Accept: " + accept + b"\r\n\r\n"
                             + bytes((0x81, len(greeting))) + greeting)
                release.wait(15)  # never reads again

        threading.Thread(target=accept_and_stall, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % listener.getsockname()[1]
        started = time.monotonic()
        with self.assertRaises(TemporaryProviderError):
            process(self.providers(timeout=1), bytes(32000 * 600), Route("es", "en", "translate"))
        self.assertLess(time.monotonic() - started, 5)

    def test_captions_ask_for_text_only(self):
        self.assertEqual(self.run_route("captions"), ("hola a todos", "hello everyone", b""))
        self.assertEqual(self.sent[-1]["response"]["output_modalities"], ["text"])

    def test_same_language_needs_no_generation(self):
        self.assertEqual(self.run_route("captions", "es"), ("hola a todos", "hola a todos", b""))
        self.assertEqual([e["type"] for e in self.sent], ["session.update"])

    def test_nothing_recognised_is_not_an_error(self):
        self.transcript = None
        self.assertEqual(self.run_route(), ("", "", b""))

    def test_a_slot_still_being_released_is_retried(self):
        self.busy = 2
        self.assertEqual(self.run_route()[1], "hello everyone")
        self.assertEqual(self.connections, 3)

    def test_always_busy_and_failed_responses_are_temporary(self):
        self.busy = 10**6
        with self.assertRaisesRegex(TemporaryProviderError, "sesiones libres"):
            process(self.providers(timeout=1), b"\0\0", Route("es", "en", "translate"))
        self.busy, self.status = 0, "failed"
        with self.assertRaises(TemporaryProviderError):
            self.run_route()

    def test_deadline_during_a_retry_still_reports_busy_slots(self):
        self.busy, self.silent = 1, True
        with self.assertRaisesRegex(TemporaryProviderError, "sesiones libres"):
            process(self.providers(timeout=1), b"\0\0", Route("es", "en", "translate"))

    def test_unreachable_server_and_plain_http_off_loopback(self):
        self.url = "http://127.0.0.1:1"
        with self.assertRaisesRegex(TemporaryProviderError, "Sin conexión"):
            self.run_route()
        with self.assertRaises(ProviderError):
            SpeechServer({"base_url": "http://speech.example.com", "format": "openai-realtime"})


if __name__ == "__main__":
    unittest.main()
