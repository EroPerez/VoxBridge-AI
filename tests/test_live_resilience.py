"""Live-session resilience: phrase failures and slow engines must not drop the call.

A per-phrase fatal error (local TTS hiccup, decode bug) now degrades to an
``unavailable`` result with backoff instead of stopping the session, and a
full request queue drops the oldest phrase instead of killing it.
"""
import queue
import threading
import time
import unittest
from unittest.mock import patch

from voxbridge.live import LiveProcessor, worker
from voxbridge.pipeline import Route
from voxbridge.providers import ProviderError, Providers


class ExplodingTTS:
    streams_audio = False

    def speak(self, text, language):
        raise ProviderError("fallo local simulado")


def exploding_providers():
    p = Providers()
    p.asr = type("A", (), {"transcribe": lambda self, pcm, lang: "Hola"})()
    p.translator = type("T", (), {"translate": lambda self, t, s, g: "Hello"})()
    p.tts = ExplodingTTS()
    p.s2s = None
    p.fillers = None
    p.tts_neutral = None
    return p


class WorkerResilienceTest(unittest.TestCase):
    def test_fatal_phrase_errors_keep_the_worker_alive(self):
        requests, results = queue.Queue(), queue.Queue()
        done = threading.Event()

        def run():
            try:
                worker("unused.json", False, [Route("es", "en", "translate")],
                       requests, results)
            finally:
                done.set()

        thread = threading.Thread(target=run, daemon=True)
        with patch("voxbridge.live.load_providers", return_value=exploding_providers()):
            thread.start()
            requests.put(("segment", 0, time.monotonic(), b"\x00\x00" * 320))
            requests.put(("segment", 0, time.monotonic(), b"\x00\x00" * 320))
            unavailable = []
            deadline = time.monotonic() + 10
            while len(unavailable) < 2 and time.monotonic() < deadline:
                try:
                    msg = results.get(timeout=1)
                except queue.Empty:
                    continue
                if msg[0] == "unavailable":
                    unavailable.append(msg)
            self.assertFalse(done.is_set(), "worker died on a phrase error")
            self.assertEqual(len(unavailable), 2)
            requests.put(None)
            thread.join(timeout=5)
        self.assertTrue(done.is_set())  # worker exited on the sentinel


class StallDropsOldestTest(unittest.TestCase):
    def make_processor(self):
        proc = object.__new__(LiveProcessor)
        proc.routes = (Route("es", "en", "translate"), Route("en", "es", "mute"))
        proc.segmenters = [FakeSegmenter(), FakeSegmenter()]
        proc.acc = [bytearray(), bytearray()]
        proc.next_partial = [0.0, 0.0]
        proc.partial_interval = 1.0
        proc.stream_captions = False
        proc.streams = [True, False]
        proc.json_events = False
        proc.show_captions = False
        proc.levels = [0, 0]
        proc.last_levels = time.monotonic()
        proc.dropped = 0
        proc.full_since = None
        proc.stall_seconds = 1
        proc.requests = FakeRequests()
        return proc

    def test_stalled_queue_drops_the_oldest_phrase_instead_of_stopping(self):
        proc = self.make_processor()
        proc.full_since = time.monotonic() - 60  # already stalled
        proc.accept(0, b"\x00\x00" * 320)  # must not raise
        self.assertEqual(proc.dropped, 1)
        self.assertEqual(proc.requests.dropped, 1)

    def test_fresh_backlog_only_skips_the_new_phrase(self):
        proc = self.make_processor()
        proc.accept(0, b"\x00\x00" * 320)  # full_since set now, below stall
        self.assertEqual(proc.dropped, 1)
        self.assertEqual(proc.requests.dropped, 0)


class FakeSegmenter:
    def feed(self, frame):
        return b"segmento"


class FakeRequests:
    def __init__(self):
        self.dropped = 0

    def put_nowait(self, item):
        raise queue.Full()

    def get_nowait(self):
        self.dropped += 1
        return b"old"

    def qsize(self):
        return 4


if __name__ == "__main__":
    unittest.main()