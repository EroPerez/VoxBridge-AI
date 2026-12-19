"""Loop-delay calibration for echo cancellation (backlog F1-06 phase 2b tuning).

Plays a known preamble tone followed by noise bursts at fixed offsets, then
locates the echo in a microphone recording. The recording starts ``settle``
seconds *before* playback, so the preamble echo position in the recording is
the loop delay itself: ``D = position/rate − settle``. The three bursts at
known offsets verify echo-train consistency (same path, so the spacing must
be preserved); they never anchor the absolute delay.

Because both streams use the same stream parameters, the parec/pacat startup
asymmetry largely cancels (residual ~15 ms, stated by the CLI). The
measurement is backend-independent — it characterises the physical path, so
the same value serves the PipeWire-Pulse, JACK and file-based routes.
Portable stdlib only; platform plumbing lives in scripts/calibrate_echo.py.
"""
import math
import random

RATE = 16000
PREAMBLE_MS = 150              # continuous tone: anchors the recording timeline
PREAMBLE_HZ = 1000.0
PREAMBLE_LEVEL = 12000
BURST_MS = 30                  # sharp noise burst: consistency markers
BURST_LEVEL = 15000
BURSTS_AT_MS = (700, 950, 1200)  # offsets from the first played sample
BURST_TOLERANCE_MS = 30        # max echo-train spacing deviation (unreliable above)
MAX_DELAY_MS = 400             # AcousticFilter ceiling (voxbridge.echo)
_BURST_SEED = 20261219         # deterministic template for reproducibility


class CalibrationError(RuntimeError):
    """No usable calibration echo; the message is user-facing (fail closed)."""


def _burst(rate=RATE):
    """The deterministic noise burst shared by playback and alignment."""
    rng = random.Random(_BURST_SEED)
    return [int(BURST_LEVEL * rng.uniform(-1.0, 1.0))
            for _ in range(rate * BURST_MS // 1000)]


def played_signal(rate=RATE):
    """Preamble tone, silence, then bursts at BURSTS_AT_MS (list of int16)."""
    total = rate * (BURSTS_AT_MS[-1] + BURST_MS + 50) // 1000
    out = [0] * total
    for i in range(rate * PREAMBLE_MS // 1000):
        # Cosine starts at full level: a sharp onset survives attenuation.
        out[i] = int(PREAMBLE_LEVEL * math.cos(2 * math.pi * PREAMBLE_HZ * i / rate))
    burst = _burst(rate)
    for ms in BURSTS_AT_MS:
        at = rate * ms // 1000
        for j, sample in enumerate(burst):
            out[at + j] = sample
    return out


def _mean_square(samples, start, window):
    chunk = samples[start:start + window]
    return sum(x * x for x in chunk) / len(chunk)


def _coarse_onset(samples, rate):
    """First sustained energy rise above the noise floor; sample index or None."""
    window = rate * 5 // 1000
    env = [_mean_square(samples, start, window)
           for start in range(0, len(samples) - window + 1, window)]
    if not env:
        return None
    floor = sorted(env)[len(env) // 2]
    peak = max(env)
    if peak <= floor * 4:
        return None
    threshold = floor + (peak - floor) * 0.3
    for index, energy in enumerate(env):
        if energy >= threshold:
            return index * window
    return None


def _align_tone(samples, rate, coarse, span_ms=12):
    """Refine the preamble onset to ~1 ms via its rising step edge.

    The preamble is a step from silence to full level; the acoustic path may
    shift phase but never the edge, so an amplitude threshold crossing on a
    short-time RMS envelope locates the onset without the phase ambiguity a
    quadrature tone correlation would have. Returns ``(onset, peak_rms,
    floor_rms)``; the RMS pair doubles as the echo-to-noise ratio.
    """
    step = rate // 1000                       # 1 ms analysis step
    span = rate * span_ms // 1000
    start = max(0, coarse - span)
    stop = min(len(samples) - step, coarse + span)
    envelope = []
    for s in range(start, stop, step):
        chunk = samples[s:s + step]
        envelope.append((s, math.sqrt(sum(x * x for x in chunk) / len(chunk))))
    if not envelope:
        return coarse, 0.0, 0.0
    peak = max(rms for _, rms in envelope)
    floor = sorted(rms for _, rms in envelope)[len(envelope) // 2]
    threshold = (peak + floor) / 2
    for s, rms in envelope:
        if rms >= threshold:
            return s, peak, floor
    return coarse, peak, floor


def _align_burst(samples, rate, expected):
    """Noise-template correlation around the expected echo position.

    The search window (±40 ms) is deliberately wider than the consistency
    tolerance (30 ms) so a genuinely scattered echo is measured — and then
    rejected — instead of being clamped inside the window. Returns None when
    the window falls off the end of the recording.
    """
    template = _burst(rate)
    span = rate * 40 // 1000
    start = max(0, expected - span)
    stop = min(len(samples) - len(template), expected + span)
    if start > stop:
        return None
    best, best_shift = -1.0, expected
    for shift in range(start, stop + 1):
        correlation = sum(samples[shift + j] * unit
                          for j, unit in enumerate(template))
        if correlation > best:
            best, best_shift = correlation, shift
    return best_shift


def estimate_delay_ms(captured, settle_s, rate=RATE):
    """Loop delay (ms) from a microphone recording of the calibration signal.

    ``captured`` is a list of int16 samples taken ``settle_s`` seconds after
    the recording started and before playback began. Raises ``CalibrationError``
    when no usable echo is detected, so callers fail closed instead of
    guessing a delay.
    """
    captured = [max(-32768, min(32767, int(x))) for x in captured]
    if len(captured) < rate:
        raise CalibrationError("Grabación demasiado corta para calibrar.")
    median_abs = sorted(abs(x) for x in captured)[len(captured) // 2]
    noise_rms = 1.25 * median_abs if median_abs else 1e-9
    coarse = _coarse_onset(captured, rate)
    if coarse is None:
        raise CalibrationError(
            "No se detectó ninguna señal en la grabación. Verifica que el "
            "micrófono seleccionado capta los altavoces y sube el volumen.")
    preamble_at, peak_rms, _ = _align_tone(captured, rate, coarse)
    ratio = peak_rms / noise_rms
    if ratio < 3:
        raise CalibrationError(
            "El eco de calibración es demasiado débil frente al ruido. "
            "Acerca el micrófono a los altavoces o sube el volumen de reproducción.")
    offsets = []
    for ms in BURSTS_AT_MS:
        # Bursts keep their played spacing in the echo (same acoustic path).
        expected = preamble_at + rate * ms // 1000
        at = _align_burst(captured, rate, expected)
        if at is None:
            raise CalibrationError(
                "Los pulsos de control salieron de la grabación; el retardo "
                "medido es demasiado grande para calibrar.")
        offsets.append(int((at - expected) * 1000 / rate))
    worst = max(abs(d) for d in offsets)
    if worst > BURST_TOLERANCE_MS:
        raise CalibrationError(
            "Los ecos de los pulsos no conservan su espaciado (±%d ms); la "
            "medición no es fiable. Repite en un entorno más silencioso." % worst)
    delay_ms = int(preamble_at * 1000 / rate) - int(settle_s * 1000)
    return {"delay_ms": delay_ms, "bursts_offset_ms": offsets,
            "echo_ratio": round(ratio, 1)}