"""Optional local SpeexDSP AEC for explicitly aligned 16 kHz PCM frames."""
import ctypes as C
from ctypes.util import find_library
from collections import deque
import math
import time

FRAME_BYTES = 640
SAMPLES = 320
RATE = 16000
SILENCE = bytes(FRAME_BYTES)


class EchoCanceller:
    def __init__(self, tail_ms=160, library=None):
        if not isinstance(tail_ms, int) or not 40 <= tail_ms <= 500:
            raise ValueError("Echo tail must be 40–500 ms")
        name = library or find_library("speexdsp")
        if not name:
            raise RuntimeError("SpeexDSP audio library not installed")
        self.lib = C.CDLL(name)
        ptr = C.POINTER(C.c_int16)
        bindings = {"speex_echo_state_init": ([C.c_int,C.c_int], C.c_void_p),
                    "speex_echo_state_destroy": ([C.c_void_p], None),
                    "speex_echo_state_reset": ([C.c_void_p], None),
                    "speex_echo_ctl": ([C.c_void_p,C.c_int,C.c_void_p], C.c_int),
                    "speex_echo_cancellation": ([C.c_void_p,ptr,ptr,ptr], None)}
        for name, (args, ret) in bindings.items():
            fn = getattr(self.lib, name)
            fn.argtypes, fn.restype = args, ret
        self.state = self.lib.speex_echo_state_init(SAMPLES, RATE * tail_ms // 1000)
        if not self.state:
            raise RuntimeError("Cannot initialize SpeexDSP echo canceller")
        rate = C.c_int(RATE)
        if self.lib.speex_echo_ctl(self.state, 24, C.byref(rate)) != 0:
            self.close()
            raise RuntimeError("Cannot configure SpeexDSP sampling rate")
        self.output = (C.c_int16 * SAMPLES)()

    def cancel(self, capture, reference):
        if not self.state or len(capture) != FRAME_BYTES or len(reference) != FRAME_BYTES:
            raise ValueError("AEC requires open state and exact 20 ms frames")
        a = (C.c_int16 * SAMPLES).from_buffer_copy(capture)
        b = (C.c_int16 * SAMPLES).from_buffer_copy(reference)
        self.lib.speex_echo_cancellation(self.state, a, b, self.output)
        return bytes(self.output)

    def reset(self):
        if self.state:
            self.lib.speex_echo_state_reset(self.state)

    def close(self):
        if self.state:
            self.lib.speex_echo_state_destroy(self.state)
            self.state = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class PlaybackReference:
    """Software estimated render timeline; calibrated device delay is necessary."""
    def __init__(self, delay_ms, clock=time.monotonic):
        if not isinstance(delay_ms,int) or not 0 <= delay_ms <= 400:
            raise ValueError("Echo delay must be 0–400 ms")
        self.delay = delay_ms / 1000
        self.clock = clock
        self.frames = deque(maxlen=150)
        self.partial = bytearray()
        self.next_time = None

    def rendered(self, data):
        if len(data) > FRAME_BYTES * 8:
            raise ValueError("Unexpected render burst")
        self.partial.extend(data)
        while len(self.partial) >= FRAME_BYTES:
            now = self.clock()
            when = max(now, self.next_time or now)
            if when-now > 2:
                raise RuntimeError("Render reference backlog exceeded")
            self.frames.append((when, bytes(self.partial[:FRAME_BYTES])))
            del self.partial[:FRAME_BYTES]
            self.next_time = when + .020

    def reference(self):
        target = self.clock() - self.delay
        while self.frames and self.frames[0][0] < target - .025:
            self.frames.popleft()
        if self.frames and abs(self.frames[0][0] - target) <= .025:
            return self.frames.popleft()[1]
        return SILENCE


class AcousticFilter:
    def __init__(self, delay_ms, tail_ms=160):
        self.reference = PlaybackReference(delay_ms)
        self.engine = EchoCanceller(tail_ms)
    def rendered(self, data):
        self.reference.rendered(data)
    def capture(self, frame):
        return self.engine.cancel(frame, self.reference.reference())
    def close(self):
        self.engine.close()
