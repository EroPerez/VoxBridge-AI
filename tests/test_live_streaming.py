import io
import json
import queue
import threading
import time
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from voxbridge.live import MAX_AGE, LiveProcessor, worker
from voxbridge.pipeline import Route, Segmenter, process, process_stream
from voxbridge.providers import ProviderError, Providers
from voxbridge.studio import Session


class StreamTTS:
    """Streaming-capable fake TTS provider."""

    def __init__(self, chunks):
        self.chunks = chunks
        self.calls = []

    def speak_stream(self, text, language):
        self.calls.append((text, language))
        return iter(self.chunks)

    def speak(self, text, language):
        return b"".join(self.chunks)


class BatchTTS:
    """Legacy non-streaming fake TTS provider without speak_stream."""

    def __init__(self, audio):
        self.audio = audio

    def speak(self, text, language):
        return self.audio


def fake_providers(asr="Hola", translated="Hello", tts=None):
    p = Providers(Mock(), Mock(), tts if tts is not None else StreamTTS([]))
    p.asr.transcribe.return_value = asr
    p.translator.translate.return_value = translated
    return p


def make_processor(json_events=False, show_captions=True):
    proc = object.__new__(LiveProcessor)
    proc.routes = (Route("es", "en", "translate"), Route("en", "es", "captions"))
    proc.segmenters = [Segmenter(), Segmenter()]
    proc.json_events = json_events
    proc.show_captions = show_captions
    proc.levels = [0, 0]
    proc.last_levels = time.monotonic() + 100
    proc.results = queue.Queue()
    proc.process = Mock()
    proc.process.is_alive.return_value = True
    return proc


class FlakyTTS:
    """Slow on the first call (stale synthesis), fast afterwards."""

    def __init__(self, chunks, delay=0.2):
        self.chunks = chunks
        self.delay = delay
        self.calls = 0

    def speak_stream(self, text, language):
        self.calls += 1
        if self.calls == 1:
            time.sleep(self.delay)
        return iter(self.chunks)

    def speak(self, text, language):
        return b"".join(self.chunks)


class ProcessStreamTest(unittest.TestCase):
    def test_text_precedes_synthesized_chunks(self):
        p = fake_providers(tts=StreamTTS([b"\x01\x00" * 100, b"\x02\x00" * 100]))
        events = list(process_stream(p, bytes(640), Route("es", "en", "translate")))
        self.assertEqual(events[0], ("Hola", "Hello", None))
        self.assertEqual([event[2] for event in events[1:]], [b"\x01\x00" * 100, b"\x02\x00" * 100])
        self.assertEqual(p.tts.calls, [("Hello", "en")])

    def test_captions_mode_emits_text_without_tts(self):
        p = fake_providers(tts=StreamTTS([]))
        self.assertEqual(list(process_stream(p, bytes(640), Route("es", "en", "captions"))),
                         [("Hola", "Hello", None)])
        self.assertEqual(p.tts.calls, [])

    def test_original_and_mute_modes_yield_nothing(self):
        for mode in ("original", "mute"):
            p = fake_providers()
            self.assertEqual(list(process_stream(p, bytes(640), Route("es", "es", mode))), [])

    def test_fallback_for_non_streaming_providers_also_announces_text(self):
        p = fake_providers(tts=BatchTTS(b"\x03\x00" * 50))
        events = list(process_stream(p, bytes(640), Route("es", "en", "translate")))
        self.assertEqual(events, [("Hola", "Hello", None), ("Hola", "Hello", b"\x03\x00" * 50)])

    def test_aggregate_matches_non_streaming_process(self):
        chunks = [b"\x01\x00" * 100, b"\x02\x00" * 100]
        route = Route("es", "en", "translate")
        batch = process(fake_providers(tts=StreamTTS(list(chunks))), bytes(640), route)
        streamed = list(process_stream(fake_providers(tts=StreamTTS(list(chunks))), bytes(640), route))
        self.assertEqual(batch, ("Hola", "Hello", b"".join(chunk for _, _, chunk in streamed if chunk)))

    def test_empty_odd_and_oversized_audio_fail_closed(self):
        route = Route("es", "en", "translate")
        with self.assertRaisesRegex(ProviderError, "Invalid TTS audio size"):
            list(process_stream(fake_providers(tts=StreamTTS([])), bytes(640), route))
        with self.assertRaisesRegex(ProviderError, "Invalid TTS audio size"):
            list(process_stream(fake_providers(tts=StreamTTS([b"\x01\x00\x00"])), bytes(640), route))
        with self.assertRaisesRegex(ProviderError, "Invalid TTS audio size"):
            list(process_stream(fake_providers(tts=StreamTTS([bytes(500000), bytes(500000)])), bytes(640), route))

    def test_metrics_record_every_stage(self):
        metrics = {}
        list(process_stream(fake_providers(tts=StreamTTS([b"\x01\x00" * 100])),
                            bytes(640), Route("es", "en", "translate"), metrics))
        self.assertTrue({"asr_ms", "translation_ms", "tts_ms"} <= set(metrics))


class WorkerProtocolTest(unittest.TestCase):
    def run_worker(self, tts_chunks):
        requests, results = queue.Queue(), queue.Queue()
        routes = [Route("es", "en", "translate"), Route("en", "es", "captions")]
        fake = fake_providers(tts=StreamTTS(list(tts_chunks)))
        with patch("voxbridge.live.load_providers", return_value=fake):
            requests.put((0, time.monotonic(), bytes(640)))
            requests.put(None)
            worker("unused-config", False, routes, requests, results)
        messages = []
        while not results.empty():
            messages.append(results.get_nowait())
        return messages

    def test_worker_streams_text_then_chunks_then_done(self):
        messages = self.run_worker([b"\x01\x00" * 100, b"\x02\x00" * 100])
        self.assertEqual([message[0] for message in messages], ["ready", "text", "chunk", "chunk", "done"])
        self.assertEqual(messages[1][3:5], ("Hola", "Hello"))
        self.assertEqual(messages[2][3], b"\x01\x00" * 100)
        self.assertEqual(messages[4][3]["output_ms"], round(400 / 32, 1))

    def test_worker_reports_errors_without_audio(self):
        requests, results = queue.Queue(), queue.Queue()
        fake = fake_providers(tts=StreamTTS([]))
        with patch("voxbridge.live.load_providers", return_value=fake):
            requests.put((0, time.monotonic(), bytes(640)))
            requests.put(None)
            worker("unused-config", False, [Route("es", "en", "translate")] * 2, requests, results)
        messages = [results.get_nowait() for _ in range(results.qsize())]
        self.assertEqual(messages[-1][0], "error")
        self.assertNotIn(b"\x00", b"".join(m[3] for m in messages if m[0] == "chunk"))

    def test_worker_cancels_stale_synthesis_and_survives(self):
        requests, results = queue.Queue(), queue.Queue()
        routes = [Route("es", "en", "translate"), Route("en", "es", "captions")]
        fake = fake_providers(tts=FlakyTTS([b"\x01\x00" * 100]))
        messages = []
        with patch("voxbridge.live.load_providers", return_value=fake):
            thread = threading.Thread(target=worker, args=("unused-config", False, routes, requests, results),
                                      kwargs={"max_age": 0.05}, daemon=True)
            thread.start()
            requests.put((0, time.monotonic(), bytes(640)))
            while len(messages) < 3:
                messages.append(results.get(timeout=5))
            self.assertEqual([message[0] for message in messages], ["ready", "text", "canceled"])
            self.assertGreaterEqual(messages[2][3], 100)
            # Fresh speech arriving after the cancellation is served normally.
            requests.put((0, time.monotonic(), bytes(640)))
            requests.put(None)
            thread.join(timeout=10)
            while not results.empty():
                messages.append(results.get_nowait())
        self.assertEqual([message[0] for message in messages[3:]], ["text", "chunk", "done"])

    def test_worker_cancels_before_text_when_recognition_is_stale(self):
        requests, results = queue.Queue(), queue.Queue()
        fake = fake_providers(tts=StreamTTS([b"\x01\x00" * 10]))
        fake.asr.transcribe.side_effect = lambda pcm, language: time.sleep(0.2) or "Hola"
        with patch("voxbridge.live.load_providers", return_value=fake):
            requests.put((0, time.monotonic(), bytes(640)))
            requests.put(None)
            worker("unused-config", False, [Route("es", "en", "translate")] * 2,
                   requests, results, max_age=0.05)
        messages = [results.get_nowait() for _ in range(results.qsize())]
        self.assertEqual([message[0] for message in messages], ["ready", "canceled"])

    def test_stale_backlog_before_inference_still_stops_session(self):
        requests, results = queue.Queue(), queue.Queue()
        fake = fake_providers(tts=StreamTTS([b"\x01\x00" * 10]))
        with patch("voxbridge.live.load_providers", return_value=fake):
            requests.put((0, time.monotonic() - MAX_AGE - 1, bytes(640)))
            requests.put(None)
            worker("unused-config", False, [Route("es", "en", "translate")] * 2, requests, results)
        messages = [results.get_nowait() for _ in range(results.qsize())]
        self.assertEqual(messages[-1][0], "error")
        self.assertEqual(messages[-1][1], "ProviderError")


class DrainTest(unittest.TestCase):
    def test_chunks_are_yielded_and_events_emitted_in_order(self):
        proc = make_processor(json_events=True)
        created = time.monotonic()
        proc.results.put(("text", 0, created, "Hola", "Hello", {"asr_ms": 1.0}))
        proc.results.put(("chunk", 0, created, b"\x01\x00" * 100))
        proc.results.put(("done", 0, created, {"asr_ms": 1.0, "output_ms": 6.2}))
        output = io.StringIO()
        with redirect_stdout(output):
            audio = list(proc.drain())
        self.assertEqual(audio, [(0, b"\x01\x00" * 100)])
        events = [json.loads(line.removeprefix("VB_EVENT ")) for line in output.getvalue().splitlines()]
        self.assertEqual([event["type"] for event in events], ["caption", "metrics"])
        self.assertEqual(events[0]["original"], "Hola")
        self.assertEqual(events[1]["channel"], 0)
        self.assertEqual(events[1]["output_ms"], 6.2)

    def test_plain_captions_render_bilingually(self):
        proc = make_processor()
        proc.results.put(("text", 1, time.monotonic(), "Hello", "Hola", {}))
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(list(proc.drain()), [])
        self.assertIn("[THEM] Hello", output.getvalue())
        self.assertIn("→ Hola", output.getvalue())

    def test_captions_can_be_disabled_without_dropping_audio(self):
        proc = make_processor(show_captions=False)
        proc.results.put(("text", 0, time.monotonic(), "Hola", "Hello", {}))
        proc.results.put(("chunk", 0, time.monotonic(), b"\x01\x00" * 50))
        output = io.StringIO()
        with redirect_stdout(output):
            audio = list(proc.drain())
        self.assertEqual(audio, [(0, b"\x01\x00" * 50)])
        self.assertEqual(output.getvalue(), "")

    def test_stale_text_and_chunks_fail_closed(self):
        stale = time.monotonic() - MAX_AGE - 1
        for message in (("text", 0, stale, "Hola", "Hello", {}), ("chunk", 0, stale, b"\x01\x00" * 10)):
            proc = make_processor()
            proc.results.put(message)
            with self.assertRaisesRegex(ProviderError, "Stale speech"):
                list(proc.drain())

    def test_canceled_events_emit_diagnostics_without_audio(self):
        proc = make_processor(json_events=True)
        proc.results.put(("text", 0, time.monotonic(), "Hola", "Hello", {}))
        proc.results.put(("canceled", 0, time.monotonic(), 234.5))
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(list(proc.drain()), [])
        events = [json.loads(line.removeprefix("VB_EVENT ")) for line in output.getvalue().splitlines()]
        self.assertEqual([event["type"] for event in events], ["caption", "canceled"])
        self.assertEqual(events[1], {"type": "canceled", "channel": 0, "latency_ms": 234.5})

    def test_studio_surfaces_cancellation_in_activity_log(self):
        session = Session()
        lines = ["ACTIVE — phrase interpretation",
                 "VB_EVENT " + json.dumps({"type": "canceled", "channel": 0, "latency_ms": 120.0})]
        class Child:
            stdout = io.StringIO("\n".join(lines))
            def wait(self):
                return 0
        session.status = "starting"
        session.read(Child())
        self.assertTrue(any(event["kind"] == "log" and "canceled" in event["text"]
                            for event in session.events))

    def test_worker_failure_and_unknown_events_stop_session(self):
        proc = make_processor()
        proc.results.put(("error", "ValueError"))
        with self.assertRaisesRegex(ProviderError, "worker failed"):
            list(proc.drain())
        proc = make_processor()
        proc.results.put(("speech", 0, time.monotonic(), "", "", b"", {}))
        with self.assertRaisesRegex(ProviderError, "Unexpected inference event"):
            list(proc.drain())

    def test_worker_forwards_only_curated_provider_error_text(self):
        from voxbridge.live import safe_detail
        detail = safe_detail(ProviderError("Required local model missing: /home/u/models/en-es/ct2 " + "x" * 400))
        self.assertIn("<ruta>", detail)
        self.assertNotIn("/home/u", detail)
        self.assertLessEqual(len(detail), 160)
        self.assertEqual(safe_detail(ValueError("secret /etc/passwd")), "")
        requests, results = queue.Queue(), queue.Queue()
        with patch("voxbridge.live.load_providers", side_effect=ProviderError("Hex local API request failed")):
            worker("unused-config", False, [Route("es", "en", "translate")] * 2, requests, results)
        self.assertEqual(results.get_nowait(), ("error", "ProviderError", "Hex local API request failed"))

    def test_init_failure_message_includes_detail_without_misleading_hint(self):
        from voxbridge.live import LiveProcessor
        ctx = Mock()
        class MpQueue(queue.Queue):
            def cancel_join_thread(self): pass
            def close(self): pass
            def join_thread(self): pass
        ctx.Queue.side_effect = lambda size=0: MpQueue()
        def fake_process(target, args, daemon):
            proc = Mock()
            proc.start.side_effect = lambda: args[4].put(("error", "ProviderError", "Hex live engine unavailable"))
            proc.is_alive.return_value = True
            return proc
        ctx.Process.side_effect = fake_process
        with patch("voxbridge.live.mp.get_context", return_value=ctx):
            with self.assertRaises(ProviderError) as ctx_err:
                LiveProcessor("unused-config", False, [Route("es", "en", "translate")] * 2)
        message = str(ctx_err.exception)
        self.assertIn("(ProviderError): Hex live engine unavailable", message)
        self.assertNotIn("model paths", message)


if __name__ == "__main__":
    unittest.main()