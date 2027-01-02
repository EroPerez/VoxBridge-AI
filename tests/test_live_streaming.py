import io
import json
import queue
import struct
import threading
import time
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from voxbridge.live import MAX_AGE, MAX_QUEUE, PARTIAL_HEADROOM, LiveProcessor, worker
from voxbridge.pipeline import Route, Segmenter, process, process_stream
from voxbridge.providers import ProviderError, Providers, TemporaryProviderError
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
    proc.stream_captions = False
    proc.streams = [True, True]
    proc.acc = [bytearray(), bytearray()]
    proc.next_partial = [0.0, 0.0]
    proc.partial_text = ["", ""]
    proc.partial_interval = 1.0
    proc.requests = Mock()
    proc.requests.qsize.return_value = 0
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

    def test_first_audio_metric_measures_time_to_first_chunk(self):
        metrics = {}
        list(process_stream(fake_providers(tts=StreamTTS([b"\x01\x00" * 100, b"\x02\x00" * 100])),
                            bytes(640), Route("es", "en", "translate"), metrics))
        # First audio is timed from the first synthesized piece, not the last.
        self.assertIn("tts_first_ms", metrics)
        self.assertLessEqual(metrics["tts_first_ms"], metrics["tts_ms"])
        # Only the live worker knows when speech ended.
        self.assertNotIn("first_audio_ms", metrics)

    def test_one_shot_fallback_reports_first_audio_equal_to_tts(self):
        metrics = {}
        list(process_stream(fake_providers(tts=BatchTTS(b"\x03\x00" * 50)),
                            bytes(640), Route("es", "en", "translate"), metrics))
        self.assertEqual(metrics["tts_first_ms"], metrics["tts_ms"])


class WorkerProtocolTest(unittest.TestCase):
    def run_worker(self, tts_chunks):
        requests, results = queue.Queue(), queue.Queue()
        routes = [Route("es", "en", "translate"), Route("en", "es", "captions")]
        fake = fake_providers(tts=StreamTTS(list(tts_chunks)))
        with patch("voxbridge.live.load_providers", return_value=fake):
            requests.put(("segment", 0, time.monotonic(), bytes(640)))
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

    def test_ready_message_declares_the_real_streaming_capability(self):
        # The fake TTS above streams; a one-shot provider must report False.
        requests, results = queue.Queue(), queue.Queue()
        fake = fake_providers(tts=BatchTTS(b"\x01\x00" * 10))
        with patch("voxbridge.live.load_providers", return_value=fake):
            requests.put(None)
            worker("unused-config", False, [Route("es", "en", "translate")] * 2, requests, results)
        msg = results.get_nowait()
        self.assertEqual(msg[:3], ("ready", False, False))
        self.assertEqual(msg[3]["tts_streaming"], False)
        self.assertEqual(msg[3]["asr"], "local")

    def test_ready_message_reports_true_for_a_streaming_tts(self):
        requests, results = queue.Queue(), queue.Queue()
        fake = fake_providers(tts=StreamTTS([b"\x01\x00" * 10]))
        fake.tts.streams_audio = True  # declared capability, like Piper
        with patch("voxbridge.live.load_providers", return_value=fake):
            requests.put(None)
            worker("unused-config", False, [Route("es", "en", "translate")] * 2, requests, results)
        msg = results.get_nowait()
        self.assertEqual(msg[:3], ("ready", False, True))
        self.assertEqual(msg[3]["tts_streaming"], True)

    def test_worker_degrades_phrase_errors_to_unavailable(self):
        requests, results = queue.Queue(), queue.Queue()
        fake = fake_providers(tts=StreamTTS([]))
        with patch("voxbridge.live.load_providers", return_value=fake):
            requests.put(("segment", 0, time.monotonic(), bytes(640)))
            requests.put(None)
            worker("unused-config", False, [Route("es", "en", "translate")] * 2, requests, results)
        messages = [results.get_nowait() for _ in range(results.qsize())]
        # A phrase-level failure no longer stops the session: the phrase is
        # reported as unavailable and no bogus audio is ever emitted.
        self.assertEqual(messages[-1][0], "unavailable")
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
            requests.put(("segment", 0, time.monotonic(), bytes(640)))
            while len(messages) < 3:
                messages.append(results.get(timeout=5))
            self.assertEqual([message[0] for message in messages], ["ready", "text", "canceled"])
            self.assertGreaterEqual(messages[2][3], 100)
            # Fresh speech arriving after the cancellation is served normally.
            requests.put(("segment", 0, time.monotonic(), bytes(640)))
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
            requests.put(("segment", 0, time.monotonic(), bytes(640)))
            requests.put(None)
            worker("unused-config", False, [Route("es", "en", "translate")] * 2,
                   requests, results, max_age=0.05)
        messages = [results.get_nowait() for _ in range(results.qsize())]
        self.assertEqual([message[0] for message in messages], ["ready", "canceled"])
        fake.translator.translate.assert_not_called()

    def test_outage_backs_off_then_resumes_on_new_audio(self):
        requests, results = queue.Queue(), queue.Queue()
        fake = fake_providers()
        fake.asr.transcribe.side_effect = [TemporaryProviderError(), TemporaryProviderError(), "Hello"]
        clock = [10]
        def next_job():
            clock[0] = next(times)
            return ("segment", 1, clock[0], bytes(640)) if clock[0] else None
        times = iter([10, 11, 11.5, 13, 0])
        with patch("voxbridge.live.load_providers", return_value=fake), \
                patch("voxbridge.live.time.monotonic", side_effect=lambda: clock[0]), \
                patch.object(requests, "get", side_effect=next_job):
            worker("unused", True, [Route("en","es","captions")]*2, requests, results)
        self.assertEqual([m[0] for m in results.queue],
                         ["ready","unavailable","unavailable","unavailable","text","done"])
        self.assertEqual(fake.asr.transcribe.call_count,3)

    def test_stale_backlog_skips_inference_and_serves_fresh_speech(self):
        requests, results = queue.Queue(), queue.Queue()
        fake = fake_providers(tts=StreamTTS([b"\x01\x00" * 10]))
        with patch("voxbridge.live.load_providers", return_value=fake):
            requests.put(("segment", 0, time.monotonic() - MAX_AGE - 1, bytes(640)))
            requests.put(("segment", 1, time.monotonic(), bytes(640)))
            requests.put(None)
            worker("unused-config", False, [Route("es", "en", "translate")] * 2, requests, results)
        messages = [results.get_nowait() for _ in range(results.qsize())]
        self.assertEqual([m[0] for m in messages], ["ready","canceled","text","chunk","done"])
        fake.asr.transcribe.assert_called_once()

    def test_transient_failure_does_not_replay_audio_or_stop_next_phrase(self):
        requests, results = queue.Queue(), queue.Queue()
        fake = fake_providers()
        fake.asr.transcribe.side_effect = [TemporaryProviderError("private"), "Hello"]
        with patch("voxbridge.live.load_providers", return_value=fake):
            for ch in (0, 1):
                requests.put(("segment", ch, time.monotonic(), bytes(640)))
            requests.put(None)
            worker("unused", True, [Route("en","es","captions")]*2, requests, results)
        messages = list(results.queue)
        self.assertEqual([m[0] for m in messages], ["ready","unavailable","text","done"])
        self.assertNotIn("private",repr(messages))
        self.assertEqual(fake.asr.transcribe.call_count,2)

    def test_worker_emits_partial_transcripts(self):
        requests, results = queue.Queue(), queue.Queue()
        fake = fake_providers()
        with patch("voxbridge.live.load_providers", return_value=fake):
            requests.put(("partial", 0, time.monotonic(), bytes(640)))
            requests.put(None)
            worker("unused-config", False, [Route("es", "en", "translate")] * 2, requests, results)
        messages = [results.get_nowait() for _ in range(results.qsize())]
        self.assertEqual([m[0] for m in messages], ["ready", "partial"])
        self.assertEqual(messages[1][3], "Hola")
        fake.asr.transcribe.assert_called_once()

    def test_worker_skips_stale_partials_without_inference(self):
        requests, results = queue.Queue(), queue.Queue()
        fake = fake_providers()
        with patch("voxbridge.live.load_providers", return_value=fake):
            requests.put(("partial", 0, time.monotonic() - MAX_AGE - 1, bytes(640)))
            requests.put(None)
            worker("unused-config", False, [Route("es", "en", "translate")] * 2, requests, results)
        messages = [results.get_nowait() for _ in range(results.qsize())]
        self.assertEqual([m[0] for m in messages], ["ready"])
        fake.asr.transcribe.assert_not_called()

    def test_worker_survives_failing_partial(self):
        requests, results = queue.Queue(), queue.Queue()
        fake = fake_providers(tts=StreamTTS([b"\x01\x00" * 10]))
        # First call (partial) fails; the segment call right after succeeds.
        fake.asr.transcribe.side_effect = [ProviderError("boom"), "Hola"]
        with patch("voxbridge.live.load_providers", return_value=fake):
            requests.put(("partial", 0, time.monotonic(), bytes(640)))
            requests.put(("segment", 0, time.monotonic(), bytes(640)))
            requests.put(None)
            worker("unused-config", False, [Route("es", "en", "translate")] * 2, requests, results)
        messages = [results.get_nowait() for _ in range(results.qsize())]
        self.assertEqual([m[0] for m in messages], ["ready", "text", "chunk", "done"])


class PartialGateTest(unittest.TestCase):
    def test_partials_require_an_in_progress_phrase(self):
        # Recognition models hallucinate on near-silence: frames of the
        # segmenter's silent pre-buffer must never be mirrored as partials,
        # or the UI shows preview text although nothing is being said.
        proc = make_processor(json_events=True)
        proc.stream_captions = True
        silent = struct.pack("<320h", *([10] * 320))
        loud = struct.pack("<320h", *([2000] * 320))
        proc.accept(0, silent)
        proc.requests.put_nowait.assert_not_called()
        self.assertEqual(bytes(proc.acc[0]), b"")
        proc.accept(0, loud)  # this frame activates the segmenter
        proc.requests.put_nowait.assert_called_once()
        self.assertEqual(proc.requests.put_nowait.call_args.args[0][0], "partial")
        self.assertEqual(len(proc.acc[0]), 640)


class CutPhrasePartialTest(unittest.TestCase):
    def test_partial_captions_keep_the_audio_carried_past_a_cut(self):
        proc = make_processor()
        proc.microphone_muted = False
        proc.stream_captions = True
        proc.full_since = None
        proc.segmenters = [Segmenter(max_frames=100, cut_at_pause=True), Segmenter()]
        voiced = struct.pack("<320h", *([1000] * 320))
        for i in range(100):
            proc.accept(0, bytes(640) if 70 <= i < 80 else voiced)
        self.assertEqual(bytes(proc.acc[0]), bytes(640) * 5 + voiced * 20)


class MaxSegmentConfigTest(unittest.TestCase):
    """The adjustable phrase cap reaches both segmenters and fails closed."""

    def processor(self, **kwargs):
        from voxbridge.live import LiveProcessor
        ctx = Mock()
        class MpQueue(queue.Queue):
            def cancel_join_thread(self): pass
            def close(self): pass
            def join_thread(self): pass
        ctx.Queue.side_effect = lambda size=0: MpQueue()
        def process_factory(target, args, daemon):
            # args: (config, allow_cloud, routes, requests, results); the fake
            # worker announces readiness on the results queue when started.
            proc = Mock()
            proc.is_alive.return_value = True
            proc.start.side_effect = lambda: args[4].put(("ready", False, False))
            return proc
        ctx.Process.side_effect = process_factory
        with patch("voxbridge.live.mp.get_context", return_value=ctx), \
                patch.object(LiveProcessor, "close"):
            return LiveProcessor("unused-config", False,
                                 [Route("es", "en", "translate")] * 2, **kwargs)

    def test_default_cap_is_four_seconds(self):
        proc = self.processor()
        self.assertTrue(all(s.max_frames == 200 for s in proc.segmenters))

    def test_custom_cap_reaches_the_segmenters(self):
        proc = self.processor(max_segment_ms=2000)
        self.assertTrue(all(s.max_frames == 100 for s in proc.segmenters))

    def test_out_of_range_caps_fail_closed(self):
        for bad in (100, 9000, "x"):
            with self.assertRaises(ValueError):
                self.processor(max_segment_ms=bad)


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
            proc.results.put(("done",0,stale,{}))
            proc.results.put(("chunk",1,time.monotonic(),b"\x02\x00"))
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(list(proc.drain()),[(1,b"\x02\x00")])
            self.assertNotIn("Hola",out.getvalue())

    def test_completion_drained_too_late_keeps_the_silence_in_its_latency(self):
        proc = make_processor(json_events=True)
        stale = time.monotonic() - MAX_AGE - 1
        proc.results.put(("done", 0, stale, {"endpoint_ms": 400}))
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(list(proc.drain()), [])
        event = json.loads(output.getvalue().removeprefix("VB_EVENT "))
        self.assertEqual(event["type"], "canceled")
        self.assertGreaterEqual(event["latency_ms"], (MAX_AGE + 1) * 1000 + 400)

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

    def test_studio_surfaces_partial_captions_as_transient_events(self):
        session = Session()
        lines = ["VB_EVENT " + json.dumps({"type": "caption_partial", "channel": 0,
                                           "text": "Hola mun", "latency_ms": 120.0})]
        class Child:
            stdout = io.StringIO("\n".join(lines))
            def wait(self):
                return 0
        session.status = "active"
        session.read(Child())
        partials = [event for event in session.events if event["kind"] == "partial"]
        self.assertEqual(len(partials), 1)
        self.assertEqual(partials[0]["text"], "Hola mun")
        self.assertEqual(partials[0]["channel"], 0)
        # Clearing the transcript removes the transient previews too.
        session.clear()
        self.assertFalse([event for event in session.events if event["kind"] == "partial"])

    def test_studio_truncates_and_ignores_malformed_partials(self):
        session = Session()
        lines = ["VB_EVENT " + json.dumps({"type": "caption_partial", "channel": 1, "text": "x" * 5000}),
                 "VB_EVENT " + json.dumps({"type": "caption_partial", "channel": 5, "text": "nope"})]
        class Child:
            stdout = io.StringIO("\n".join(lines))
            def wait(self):
                return 0
        session.status = "active"
        session.read(Child())
        partials = [event for event in session.events if event["kind"] == "partial"]
        self.assertEqual(len(partials), 1)          # invalid channel ignored silently
        self.assertEqual(len(partials[0]["text"]), 4000)  # bounded like final captions

    def test_worker_failure_and_unknown_events_stop_session(self):
        proc = make_processor()
        proc.results.put(("error", "ValueError"))
        with self.assertRaisesRegex(ProviderError, "worker failed"):
            list(proc.drain())
        proc = make_processor()
        proc.results.put(("speech", 0, time.monotonic(), "", "", b"", {}))
        with self.assertRaisesRegex(ProviderError, "Unexpected inference event"):
            list(proc.drain())

    def test_worker_failure_reports_exception_type_and_curated_detail(self):
        proc = make_processor()
        proc.results.put(("error", "ProviderError", "Hex API unreachable"))
        with self.assertRaisesRegex(ProviderError, r"worker failed \(ProviderError\): Hex API unreachable; session stopped"):
            list(proc.drain())
        proc = make_processor()
        proc.results.put(("error", "ConnectionError", ""))
        with self.assertRaisesRegex(ProviderError, r"worker failed \(ConnectionError\); session stopped"):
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


class PartialStreamTest(unittest.TestCase):
    """Live partial transcripts: worker events through drain, and accept plumbing."""

    def test_partials_emit_dedupe_and_reset_on_final(self):
        proc = make_processor(json_events=True)
        now = time.monotonic()
        proc.results.put(("partial", 0, now, "Hola"))
        proc.results.put(("partial", 0, now, "Hola"))        # duplicate → dropped
        proc.results.put(("partial", 0, now, "Hola mundo"))
        proc.results.put(("text", 0, now, "Hola mundo", "Hello world", {}))
        proc.results.put(("partial", 0, now, "Hola mundo"))  # reset → emitted again
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(list(proc.drain()), [])
        events = [json.loads(line.removeprefix("VB_EVENT ")) for line in output.getvalue().splitlines()]
        self.assertEqual([e["type"] for e in events],
                         ["caption_partial", "caption_partial", "caption", "caption_partial"])
        self.assertEqual(events[0]["text"], "Hola")

    def test_stale_partial_drops_silently(self):
        proc = make_processor(json_events=True)
        proc.results.put(("partial", 0, time.monotonic() - MAX_AGE - 1, "x"))
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(list(proc.drain()), [])
        self.assertEqual(output.getvalue(), "")

    def test_plain_partials_print_provisional_lines(self):
        proc = make_processor(json_events=False, show_captions=True)
        proc.results.put(("partial", 1, time.monotonic(), "Hello there"))
        output = io.StringIO()
        with redirect_stdout(output):
            list(proc.drain())
        self.assertIn("[THEM~] Hello there", output.getvalue())

    def processor(self, interval_ms=100):
        proc = make_processor(json_events=False)
        proc.stream_captions = True
        proc.partial_interval = interval_ms / 1000
        proc.next_partial = [0.0, 0.0]
        return proc

    def test_partials_fire_on_interval_while_accumulating(self):
        proc = self.processor()
        voiced = struct.pack("<320h", *([1000] * 320))
        clock = iter([0.0, 0.05, 0.15, 0.25])
        with patch("voxbridge.live.time.monotonic", side_effect=lambda: next(clock)):
            for _ in range(4):
                proc.accept(0, voiced)
        jobs = [c.args[0] for c in proc.requests.put_nowait.call_args_list]
        self.assertEqual([j[0] for j in jobs], ["partial", "partial"])
        self.assertEqual([len(j[3]) for j in jobs], [3 * 640, 4 * 640])

    def test_segment_flush_clears_accumulator_and_sends_one_segment(self):
        proc = self.processor(interval_ms=100000)  # no partials inside the test
        voiced = struct.pack("<320h", *([1000] * 320))
        silence = bytes(640)
        proc.acc[0].extend(b"\x00" * 640)  # leftover from a previous phrase
        with patch("voxbridge.live.time.monotonic", return_value=1.0):
            for _ in range(10):
                proc.accept(0, voiced)
            for _ in range(20):
                proc.accept(0, silence)
        jobs = [c.args[0] for c in proc.requests.put_nowait.call_args_list]
        self.assertEqual([j[0] for j in jobs], ["segment"])
        self.assertEqual(len(jobs[0][3]), 30 * 640)  # 10 voiced + 20 trailing silence
        self.assertEqual(len(proc.acc[0]), 0)

    def test_partials_back_off_when_queue_carries_pending_work(self):
        # Regression: a slow worker used to let partials fill the bounded
        # queue until the next phrase segment hit queue.Full and killed the
        # session ("Speech queue full; session stopped"). Partials must back
        # off instead — they are best effort by contract.
        proc = self.processor()
        voiced = struct.pack("<320h", *([1000] * 320))
        proc.next_partial = [0.0, 0.0]
        proc.requests.qsize.return_value = MAX_QUEUE - PARTIAL_HEADROOM
        with patch("voxbridge.live.time.monotonic", return_value=5.0):
            proc.accept(0, voiced)
        proc.requests.put_nowait.assert_not_called()
        proc.requests.qsize.return_value = 0
        with patch("voxbridge.live.time.monotonic", return_value=5.0):
            proc.accept(0, voiced)
        self.assertEqual(proc.requests.put_nowait.call_count, 1)

    def test_full_queue_skips_the_phrase_instead_of_stopping_the_session(self):
        proc = self.processor()
        proc.json_events = True
        proc.requests.put_nowait.side_effect = queue.Full
        voiced = struct.pack("<320h", *([1000] * 320))
        silence = bytes(640)
        with patch("builtins.print") as out:
            for _ in range(10):
                proc.accept(0, voiced)
            for _ in range(20):
                proc.accept(0, silence)
        self.assertEqual(proc.dropped, 1)
        self.assertIn('"type": "dropped"', out.call_args_list[0].args[0])

    def test_stalled_worker_drops_the_oldest_phrase_and_survives(self):
        from voxbridge.live import STALL_SECONDS
        proc = self.processor()
        proc.requests.put_nowait.side_effect = queue.Full
        proc.full_since = 0.0
        voiced = struct.pack("<320h", *([1000] * 320))
        silence = bytes(640)
        with patch("voxbridge.live.time.monotonic", return_value=STALL_SECONDS + 5.0):
            for _ in range(10):
                proc.accept(0, voiced)
            for _ in range(20):
                proc.accept(0, silence)  # trailing silence flushes the phrase
        self.assertEqual(proc.dropped, 1)
        # The oldest queued phrase is dropped once the backlog stalls; later
        # frames only skip themselves.
        self.assertEqual(proc.requests.get_nowait.call_count, 1)

    def test_original_and_mute_routes_never_stream_partials(self):
        proc = self.processor()
        proc.routes = (Route("es", "es", "original"), Route("en", "en", "mute"))
        proc.streams = [r.mode not in ("original", "mute") for r in proc.routes]
        voiced = struct.pack("<320h", *([1000] * 320))
        with patch("voxbridge.live.time.monotonic", return_value=99.0):
            proc.accept(0, voiced)
            proc.accept(1, voiced)
        proc.requests.put_nowait.assert_not_called()


if __name__ == "__main__":
    unittest.main()
