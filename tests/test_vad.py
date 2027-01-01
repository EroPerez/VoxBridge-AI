import importlib.util
import math
import queue
import struct
import time
import unittest
from unittest.mock import patch

from voxbridge.live import _phrase
from voxbridge.pipeline import Route, Segmenter
from voxbridge.providers import Providers
from voxbridge import vad

LOUD = struct.pack("<320h", *([4000] * 320))
QUIET = bytes(640)


class Scripted:
    def __init__(self, answers):
        self.answers = iter(answers)
        self.resets = self.calls = 0

    def reset(self):
        self.resets += 1

    def __call__(self, frame):
        self.calls += 1
        return next(self.answers)


class SegmenterDetectorTests(unittest.TestCase):
    def test_loud_noise_opens_no_phrase(self):
        segmenter = Segmenter(detector=Scripted([False] * 300))
        self.assertEqual([segmenter.feed(LOUD) for _ in range(300)], [None] * 300)

    def test_noise_after_speech_closes_the_phrase(self):
        segmenter = Segmenter(detector=Scripted([True] * 10 + [False] * 20))
        phrases = [segmenter.feed(LOUD) for _ in range(30)]
        self.assertEqual(len(phrases[-1]), 30 * 640)
        self.assertEqual(segmenter.tail_ms, 400)

    def test_volume_threshold_still_applies_and_detector_sees_every_frame(self):
        detector = Scripted([True] * 40)
        segmenter = Segmenter(detector=detector)
        for _ in range(40):
            self.assertIsNone(segmenter.feed(QUIET))
        self.assertEqual((detector.calls, detector.resets), (40, 1))

    def test_forced_cut_has_no_tail(self):
        segmenter = Segmenter(max_frames=20)
        for _ in range(20):
            segmenter.feed(LOUD)
        self.assertEqual(segmenter.tail_ms, 0)


class LatencyFromEndOfSpeechTests(unittest.TestCase):
    def test_worker_counts_the_silence_already_waited(self):
        class Voice:
            def speak(self, *_):
                return b"\1\0" * 160

        class Text:
            def transcribe(self, *_):
                return "hola"

            def translate(self, *_):
                return "hello"

        results = queue.Queue()
        _phrase(Providers(Text(), Text(), Voice()), Route("es", "en", "translate"), 0,
                time.monotonic(), bytes(640), results, 20, 400)
        messages = list(results.queue)
        done = messages[-1][3]
        self.assertEqual(done["endpoint_ms"], 400)
        self.assertGreaterEqual(done["first_audio_ms"], 400)


class LoaderTests(unittest.TestCase):
    def test_rms_mode_and_unknown_mode(self):
        self.assertEqual(vad.load_detectors("rms"), ([None, None], "rms"))
        with self.assertRaises(ValueError):
            vad.load_detectors("webrtc")

    def test_auto_degrades_and_silero_fails(self):
        with patch.object(vad, "load_session", side_effect=ImportError):
            with self.assertLogs("voxbridge.vad", "WARNING"):
                self.assertEqual(vad.load_detectors("auto")[1], "rms")
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                vad.load_detectors("silero")


@unittest.skipUnless(all(map(importlib.util.find_spec, ("faster_whisper", "onnxruntime", "numpy"))),
                     "Silero model ships with faster-whisper")
class SileroModelTests(unittest.TestCase):
    def test_tone_and_noise_are_not_speech(self):
        import numpy as np
        detector = vad.load_detectors("silero")[0][0]
        tone = [int(8000 * math.sin(2 * math.pi * 440 * i / 16000)) for i in range(32000)]
        noise = np.random.default_rng(1).normal(0, 3000, 32000).astype("<i2")
        for signal in (np.array(tone, dtype="<i2"), noise):
            detector.reset()
            frames = signal.tobytes()
            flags = [detector(frames[i:i + 640]) for i in range(0, len(frames), 640)]
            self.assertLess(sum(flags), len(flags) * 0.1)


if __name__ == "__main__":
    unittest.main()
