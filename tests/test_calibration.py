"""Calibration estimator contract and CLI fail-closed behaviour."""
import json
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from voxbridge import calibration

SCRIPT = ROOT / "scripts" / "calibrate_echo.py"


def synth(delay_s, settle_s=0.3, gain=0.5, noise=120, seed=7):
    """A microphone recording of the calibration signal echoed at delay_s."""
    rng = random.Random(seed)
    played = calibration.played_signal()
    lead = int((settle_s + delay_s) * calibration.RATE)
    out = [0] * (lead + len(played) + calibration.RATE // 2)
    for i, sample in enumerate(played):
        out[lead + i] = int(sample * gain)
    return [max(-32768, min(32767, x + rng.randint(-noise, noise)))
            for x in out]


class EstimateTest(unittest.TestCase):
    def test_signal_layout(self):
        played = calibration.played_signal()
        # The cosine preamble starts at full level: a sharp, detectable onset.
        self.assertGreater(played[0], calibration.PREAMBLE_LEVEL // 2)
        burst = calibration._burst()
        for ms in calibration.BURSTS_AT_MS:
            at = calibration.RATE * ms // 1000
            self.assertEqual(played[at:at + len(burst)], burst)

    def test_recovers_known_delays(self):
        for delay in (0.02, 0.12, 0.38):
            result = calibration.estimate_delay_ms(synth(delay), settle_s=0.3)
            self.assertAlmostEqual(result["delay_ms"], round(delay * 1000),
                                   delta=6)
            for offset in result["bursts_offset_ms"]:
                self.assertLessEqual(abs(offset),
                                     calibration.BURST_TOLERANCE_MS)
            self.assertGreater(result["echo_ratio"], 3)

    def test_missing_echo_fails_closed(self):
        rng = random.Random(3)
        # Low-level noise only: no window ever rises 4× above the floor.
        noise = [rng.randint(-60, 60) for _ in range(calibration.RATE * 2)]
        with self.assertRaises(calibration.CalibrationError):
            calibration.estimate_delay_ms(noise, settle_s=0.3)

    def test_scattered_echo_train_fails_closed(self):
        # Bursts arriving 60 ms late relative to the preamble: unreliable path.
        rng = random.Random(11)
        lead = int(0.4 * calibration.RATE)
        out = [0] * (lead + int(2.6 * calibration.RATE))
        pre = int(calibration.PREAMBLE_MS * calibration.RATE / 1000)
        for i in range(pre):
            out[lead + i] = int(0.5 * calibration.PREAMBLE_LEVEL
                                * math.cos(2 * math.pi * calibration.PREAMBLE_HZ
                                           * i / calibration.RATE))
        burst = calibration._burst()
        for ms in calibration.BURSTS_AT_MS:
            at = lead + int((ms + 60) * calibration.RATE / 1000)
            for j, sample in enumerate(burst):
                out[at + j] = int(sample * 0.5)
        out = [max(-32768, min(32767, x + rng.randint(-120, 120)))
               for x in out]
        with self.assertRaises(calibration.CalibrationError) as caught:
            calibration.estimate_delay_ms(out, settle_s=0.3)
        self.assertIn("espaciado", str(caught.exception))

    def test_short_recording_fails_closed(self):
        with self.assertRaises(calibration.CalibrationError):
            calibration.estimate_delay_ms([0] * 100, settle_s=0.3)


class CliTest(unittest.TestCase):
    def run_cli(self, *args, env=None):
        return subprocess.run([sys.executable, str(SCRIPT), *args],
                              capture_output=True, text=True, env=env,
                              timeout=60)

    def test_missing_tools_fail_closed(self):
        proc = self.run_cli("--source", "x", "--sink", "y",
                            env={**os.environ, "PATH": "/nonexistent"})
        self.assertEqual(proc.returncode, 1)
        self.assertIn("pactl", proc.stderr)
        self.assertIn("pulseaudio-utils", proc.stderr)

    def test_endpoints_are_required(self):
        proc = self.run_cli()
        self.assertEqual(proc.returncode, 2)


@unittest.skipUnless(
    os.environ.get("VOXBRIDGE_CALIBRATION_LIVE") == "1"
    and shutil.which("pactl") and shutil.which("parec") and shutil.which("pacat"),
    "live calibration opt-in (transient null-sink probe, silent)")
class LiveCalibrationTest(unittest.TestCase):
    def test_null_sink_loopback_measures_a_plausible_delay(self):
        module = subprocess.check_output(
            ["pactl", "load-module", "module-null-sink",
             "sink_name=voxbridge_cal_probe"], text=True).strip()
        try:
            proc = self.run_json("--source", "voxbridge_cal_probe.monitor",
                                 "--sink", "voxbridge_cal_probe")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertTrue(data["in_range"])
            self.assertGreaterEqual(data["delay_ms"], 0)
            self.assertLessEqual(data["delay_ms"], calibration.MAX_DELAY_MS)
        finally:
            subprocess.run(["pactl", "unload-module", module],
                           capture_output=True, text=True, timeout=5)
            listing = subprocess.check_output(["pactl", "list", "short",
                                               "sinks"], text=True)
            self.assertNotIn("voxbridge_cal_probe", listing)

    def run_json(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args, "--json"],
                              capture_output=True, text=True, timeout=60)


if __name__ == "__main__":
    unittest.main()