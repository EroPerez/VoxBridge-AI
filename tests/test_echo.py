import math
import random
import struct
import unittest
from ctypes.util import find_library
from voxbridge.echo import EchoCanceller, PlaybackReference, FRAME_BYTES

class EchoTest(unittest.TestCase):
    def test_reference_timeline_and_expiration(self):
        now=[0.0]
        ref=PlaybackReference(60,lambda:now[0])
        frame=b"\x01\x00"*320
        ref.rendered(frame[:33]);ref.rendered(frame[33:])
        self.assertEqual(ref.reference(),bytes(FRAME_BYTES))
        now[0]=.060
        self.assertEqual(ref.reference(),frame)
        self.assertEqual(ref.reference(),bytes(FRAME_BYTES))
        ref.rendered(frame)
        now[0]=1
        self.assertEqual(ref.reference(),bytes(FRAME_BYTES))
    @unittest.skipUnless(find_library("speexdsp"),"SpeexDSP not installed")
    def test_real_native_echo_reduction(self):
        rng=random.Random(67)
        hist=[0]*640
        before=after=0
        with EchoCanceller() as engine:
            for i in range(500):
                far=[rng.randint(-14000,14000) for _ in range(320)]
                hist.extend(far)
                mic=[int(.5*hist[640+j-120]+.18*hist[640+j-400]) for j in range(320)]
                hist=hist[-640:]
                output=struct.unpack("<320h",engine.cancel(struct.pack("<320h",*mic),struct.pack("<320h",*far)))
                if i>=400:
                    before+=sum(x*x for x in mic)
                    after+=sum(x*x for x in output)
            self.assertGreater(10*math.log10(before/max(after,1)),15)
            with self.assertRaises(ValueError):engine.cancel(b"",b"")
        with self.assertRaises(ValueError):engine.cancel(bytes(FRAME_BYTES),bytes(FRAME_BYTES))
