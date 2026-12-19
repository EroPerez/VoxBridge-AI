"""Measure the real speaker->microphone loop delay for --echo-delay-ms.

Plays a short calibration signal (a preamble tone plus three noise bursts) to
the selected sink while recording the selected microphone, locates the echo and
reports the loop delay in milliseconds — the value ``--echo-delay-ms`` (and
Studio's echo delay control) needs. The measurement is backend-independent:
it characterises the physical path, so the same value serves the PipeWire-Pulse,
JACK and file-based routes.

Fail-closed: missing tools, unknown devices, no detectable echo or an
out-of-range result exit non-zero with an actionable message.

Usage:
  .venv/bin/python scripts/calibrate_echo.py --source MIC --sink SPEAKERS [--json]

The calibration plays ~1.3 s of audible signal through the sink (a tone and
three clicks): run it at a quiet moment. Nothing is recorded to disk beyond
the temporary measurement buffer, which is removed afterwards.
"""
import argparse
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from voxbridge.calibration import (BURSTS_AT_MS, BURST_MS, MAX_DELAY_MS,
                                   CalibrationError, estimate_delay_ms,
                                   played_signal)

SETTLE_S = 0.3                       # recording lead before playback starts
RECORD_AFTER_PLAY_S = (BURSTS_AT_MS[-1] + BURST_MS + MAX_DELAY_MS + 400) / 1000
# Stream parameters mirror adapters/linux/bridge.py: symmetric latencies keep
# the parec/pacat startup asymmetry small, and the node properties stop
# PipeWire/WirePlumber from moving the streams mid-measurement.
STREAM_OPTS = ["--raw", "--format=s16le", "--rate=16000", "--channels=1",
               "--latency-msec=20", "--process-time-msec=10",
               "--client-name=VoxBridgeCalibrate",
               "--property=node.dont-reconnect=true",
               "--property=node.dont-fallback=true",
               "--property=node.dont-move=true"]


def tool(name):
    path = shutil.which(name)
    if not path:
        raise CalibrationError(
            "Falta la herramienta %s. Instala pulseaudio-utils (dnf) o "
            "pulseaudio-utils (apt) y reintenta." % name)
    return path


def device_names(kind):
    out = subprocess.check_output([tool("pactl"), "list", "short", kind + "s"],
                                  text=True, timeout=5)
    return {line.split("\t")[1] for line in out.splitlines() if line.strip()}


def measure(source, sink):
    for name in ("pactl", "parec", "pacat"):
        tool(name)
    if source not in device_names("source"):
        raise CalibrationError(
            "La fuente %r no existe. Elige una fuente explícita con "
            "'pactl list short sources'." % source)
    if sink not in device_names("sink"):
        raise CalibrationError(
            "El sink %r no existe. Elige un sink explícito con "
            "'pactl list short sinks'." % sink)
    played = played_signal()
    signal = struct.pack("<%dh" % len(played), *played)
    with tempfile.TemporaryDirectory(prefix="voxbridge-calib-") as tmp:
        path = Path(tmp) / "mic.pcm"
        with open(path, "wb") as fh:
            rec = subprocess.Popen([tool("parec"), "--device=" + source,
                                    *STREAM_OPTS], stdout=fh,
                                   stderr=subprocess.DEVNULL,
                                   start_new_session=True)
            time.sleep(SETTLE_S)
            play = subprocess.Popen([tool("pacat"), "--device=" + sink,
                                     *STREAM_OPTS], stdin=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL,
                                    start_new_session=True)
            try:
                play.stdin.write(signal)
                play.stdin.flush()
                play.stdin.close()
            except BrokenPipeError:
                raise CalibrationError(
                    "El sink %r dejó de recibir audio a mitad de la medición."
                    % sink)
            time.sleep(RECORD_AFTER_PLAY_S)
            rec.terminate()
            rec.wait(timeout=5)
            if play.poll() is None:
                play.terminate()
                play.wait(timeout=5)
            if rec.returncode:
                raise CalibrationError(
                    "La grabación terminó con código %s (¿desapareció la "
                    "fuente?)." % rec.returncode)
            if play.returncode:
                raise CalibrationError(
                    "La reproducción terminó con código %s (¿desapareció el "
                    "sink?)." % play.returncode)
        captured = struct.unpack("<%dh" % (path.stat().st_size // 2),
                                 path.read_bytes())
    return estimate_delay_ms(list(captured), SETTLE_S)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", required=True,
                        help="fuente (micrófono) explícita que capta los altavoces")
    parser.add_argument("--sink", required=True,
                        help="sink (altavoces) que reproducirá la señal de calibración")
    parser.add_argument("--json", action="store_true",
                        help="machine-readable report")
    args = parser.parse_args(argv)
    try:
        result = measure(args.source, args.sink)
    except (CalibrationError, OSError, subprocess.SubprocessError,
            subprocess.TimeoutExpired) as exc:
        print("VoxBridge:", exc, file=sys.stderr)
        return 1
    delay = result["delay_ms"]
    if delay < 0:
        message = ("El eco llegó antes de lo previsto (ruido ambiental); "
                   "repite la medición en silencio.")
        in_range = False
    elif delay <= MAX_DELAY_MS:
        message = None
        in_range = True
    else:
        message = ("El retardo medido excede los %d ms que admite el filtro "
                   "de eco; la sesión lo rechazaría." % MAX_DELAY_MS)
        in_range = False
    if args.json:
        print(json.dumps({**result, "in_range": in_range,
                          "recommend": ("--echo-delay-ms %d" % delay)
                          if in_range else None}))
        return 0 if in_range else 1
    print("Retardo del bucle altavoz→micrófono: %d ms (±~15 ms)" % delay)
    print("Ecos de control (deben rondar 0): "
          + ", ".join("%+d" % d for d in result["bursts_offset_ms"]) + " ms")
    print("Relación eco/ruido: %.1f" % result["echo_ratio"])
    if message:
        print(message, file=sys.stderr)
        return 1
    print("Recomendación: --echo-delay-ms %d" % delay)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())