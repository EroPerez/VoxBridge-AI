"""Streaming Silero voice detection from the model bundled with faster-whisper.

No download and no extra dependency: faster-whisper ships the ONNX file and
already requires onnxruntime. faster_whisper itself is not imported, so the
audio process does not load CTranslate2 just to segment phrases.
"""
import importlib.util
import logging
from pathlib import Path

MODES = ("auto", "silero", "rms")
WINDOW = 512   # samples per inference (32 ms at 16 kHz)
CONTEXT = 64   # samples of the previous window the model expects
START = 0.5    # probability that opens speech
STOP = 0.35    # lower bound that keeps it open (hysteresis)


def model_path():
    spec = importlib.util.find_spec("faster_whisper")
    for root in getattr(spec, "submodule_search_locations", None) or ():
        found = sorted((Path(root) / "assets").glob("silero_vad*.onnx"))
        if found:
            return found[-1]
    raise RuntimeError("Silero VAD model not found: install faster-whisper")


def load_session():
    import onnxruntime
    options = onnxruntime.SessionOptions()
    options.inter_op_num_threads = options.intra_op_num_threads = 1
    options.log_severity_level = 4
    return onnxruntime.InferenceSession(str(model_path()), sess_options=options,
                                        providers=["CPUExecutionProvider"])


class SileroDetector:
    """One per audio channel: recurrent state must never mix two speakers."""

    def __init__(self, session):
        import numpy
        self.np = numpy
        self.session = session
        self.reset()

    def reset(self):
        np = self.np
        self.h = np.zeros((1, 1, 128), dtype="float32")
        self.c = np.zeros((1, 1, 128), dtype="float32")
        self.context = np.zeros(CONTEXT, dtype="float32")
        self.pending = np.zeros(0, dtype="float32")
        self.speech = False

    def __call__(self, frame):
        """Feed 16 kHz PCM16; return whether speech is currently present."""
        np = self.np
        samples = np.frombuffer(frame, dtype="<i2").astype("float32") / 32768
        self.pending = np.concatenate([self.pending, samples])
        while len(self.pending) >= WINDOW:
            window, self.pending = self.pending[:WINDOW], self.pending[WINDOW:]
            data = np.concatenate([self.context, window])[None, :]
            output, self.h, self.c = self.session.run(None, {"input": data, "h": self.h, "c": self.c})
            self.context = window[-CONTEXT:]
            self.speech = float(output.reshape(-1)[-1]) >= (STOP if self.speech else START)
        return self.speech


def load_detectors(mode="auto", count=2):
    """``(detectors, name)``; detectors are None when segmenting by volume only.

    ``auto`` uses Silero when it can be loaded and says so when it cannot;
    ``silero`` fails instead of degrading.
    """
    if mode not in MODES:
        raise ValueError("vad must be " + ", ".join(MODES))
    if mode != "rms":
        try:
            session = load_session()
            return [SileroDetector(session) for _ in range(count)], "silero"
        except Exception as exc:
            if mode == "silero":
                raise RuntimeError("Silero VAD is unavailable: " + type(exc).__name__) from exc
            logging.getLogger(__name__).warning("Silero VAD unavailable (%s); using volume only",
                                                type(exc).__name__)
    return [None] * count, "rms"
