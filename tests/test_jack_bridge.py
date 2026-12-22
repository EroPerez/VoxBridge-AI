"""JACK backend (phases 1–2b) contract tests, driven by a fake libjack server.

Live conformance (``run_conformance``) runs wherever a JACK server with a
usable libjack is reachable — PipeWire's JACK compatibility or jackd. The
bridge treats port names (what ``jack_get_ports`` returns) and port handles
(what ``jack_port_by_name`` resolves) as strictly separate things.
"""
import argparse
import io
import json
import os
import struct
import subprocess
import sys
import time
import unittest
from collections import deque
from ctypes.util import find_library
from pathlib import Path
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from adapters.jack import bridge
from tests.test_backend_contract import assert_device_schema, run_conformance


class FakeFunc:
    """Callable that tolerates ctypes attribute assignment."""

    def __init__(self, result=None):
        self.result = result
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        return self.result


class FakeServer:
    """JackServer surface over a scripted (name, flags) table."""

    def __init__(self, ports, unresolvable=(), fail_open=False):
        self.table = list(ports)
        self.unresolvable = set(unresolvable)
        self.fail_open = fail_open
        self.closed = []

    def open(self, name):
        if self.fail_open:
            raise bridge.JackError("No hay servidor JACK accesible (estado 512).")
        return "client"

    def port_names(self, client):
        return [name for name, _ in self.table]

    def resolve(self, client, name):
        if name in self.unresolvable:
            return None
        for index, (listed, _) in enumerate(self.table):
            if listed == name:
                return index + 1
        return None

    def name(self, handle):
        return self.table[handle - 1][0]

    def flags(self, handle):
        return self.table[handle - 1][1]

    def close(self, client):
        self.closed.append(client)

    def sample_rate(self, client):
        return 48000


class DiscoveryTest(unittest.TestCase):
    def test_directions_map_and_virtual_endpoints_stay_out(self):
        server = FakeServer([
            ("FirefoxBin:output_FL", bridge.JACK_PORT_IS_OUTPUT),
            ("alsa_input.Ryzen:capture_1", bridge.JACK_PORT_IS_OUTPUT),   # mic node emits
            ("RadeonHDMI:capture_FL", bridge.JACK_PORT_IS_INPUT),          # speaker consumes
            ("voxbridge_" + "a" * 32 + ":out", bridge.JACK_PORT_IS_OUTPUT),
            ("FirefoxBin:output_FL", bridge.JACK_PORT_IS_OUTPUT),          # duplicate
        ])
        devices = bridge.discover(server)
        assert_device_schema(devices)
        self.assertEqual([d["id"] for d in devices["sources"]],
                         ["FirefoxBin:output_FL", "alsa_input.Ryzen:capture_1"])
        self.assertEqual([d["id"] for d in devices["sinks"]], ["RadeonHDMI:capture_FL"])
        self.assertTrue(all(d["kind"] == "audio" and d["state"] == "IDLE"
                            and d["default"] is False and d["muted"] is False
                            for d in devices["sources"] + devices["sinks"]))
        self.assertEqual(server.closed, ["client"])

    def test_bluetooth_client_names_split_on_the_last_colon(self):
        server = FakeServer([("bluez_output.AA_BB_CC:capture_1",
                              bridge.JACK_PORT_IS_OUTPUT)])
        devices = bridge.discover(server)
        self.assertEqual(devices["sources"][0]["id"], "bluez_output.AA_BB_CC:capture_1")

    def test_listed_but_unresolvable_port_fails_closed(self):
        server = FakeServer([("Some:port", bridge.JACK_PORT_IS_OUTPUT)],
                            unresolvable=["Some:port"])
        with self.assertRaises(bridge.JackError) as caught:
            bridge.discover(server)
        self.assertIn("no lo resolvió", str(caught.exception))

    def test_missing_server_fails_closed(self):
        server = FakeServer([], fail_open=True)
        with self.assertRaises(bridge.JackError):
            bridge.discover(server)

    def test_load_library_failure_is_actionable(self):
        with patch.dict("os.environ", {"VOXBRIDGE_JACK_LIB": "/nonexistent/libjack.so"}):
            with patch.object(bridge, "_FALLBACK_LIBS", ("/nonexistent2.so",)):
                with self.assertRaises(bridge.JackError) as caught:
                    bridge.load_library()
        self.assertIn("libjack", str(caught.exception))


class JackServerTest(unittest.TestCase):
    def test_open_reports_server_state(self):
        lib = type("L", (), {})()
        for name in ("jack_client_open", "jack_get_ports", "jack_port_by_name",
                     "jack_port_name", "jack_port_flags", "jack_client_close",
                     "jack_set_process_callback", "jack_port_register", "jack_connect",
                     "jack_port_get_buffer", "jack_activate", "jack_deactivate",
                     "jack_get_sample_rate"):
            setattr(lib, name, FakeFunc(None))
        server = bridge.JackServer(lib)
        with self.assertRaises(bridge.JackError) as caught:
            server.open("x")
        self.assertIn("servidor JACK", str(caught.exception))


class CliTest(unittest.TestCase):
    def test_devices_prints_single_json_object(self):
        payload = {"sources": [], "sinks": []}
        with patch.object(bridge, "discover", return_value=payload):
            out = io.StringIO()
            with redirect_stdout(out):
                code = bridge.main(["devices", "--json-devices"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue()), payload)

    def test_devices_error_exits_nonzero_without_json(self):
        with patch.object(bridge, "discover", side_effect=bridge.JackError("caída")):
            err = io.StringIO()
            with redirect_stderr(err):
                code = bridge.main(["devices", "--json-devices"])
        self.assertEqual(code, 1)
        self.assertIn("caída", err.getvalue())

    def test_start_without_endpoints_fails_closed(self):
        err = io.StringIO()
        with redirect_stderr(err):
            code = bridge.main(["start"])
        self.assertEqual(code, 1)
        self.assertIn("Select required physical audio endpoints", err.getvalue())

    def test_stream_captions_flag_is_accepted_by_the_cli(self):
        err = io.StringIO()
        with redirect_stderr(err):
            code = bridge.main(["start", "--stream-captions"])
        self.assertEqual(code, 1)  # fails on endpoints, proving argparse knew the flag
        self.assertIn("Select required physical audio endpoints", err.getvalue())


class ResamplerTest(unittest.TestCase):
    def test_downsample_matches_ideal_ramp(self):
        res = bridge.Resampler(48000, 16000)
        out = res.process(list(range(97)))
        self.assertEqual(len(out), 33)
        self.assertEqual(out[0], 0)
        self.assertAlmostEqual(out[1], 3, delta=1)
        self.assertAlmostEqual(out[-1], 96, delta=1)

    def test_identity_rate_is_passthrough(self):
        res = bridge.Resampler(16000, 16000)
        self.assertEqual(res.process([5, 6, 7, 8]), [5, 6, 7, 8])

    def test_carry_keeps_continuity_across_calls(self):
        whole = bridge.Resampler(48000, 16000).process(list(range(97)))
        split = bridge.Resampler(48000, 16000)
        first = split.process(list(range(48)))
        second = split.process(list(range(48, 97)))
        self.assertEqual(len(first) + len(second), len(whole))
        self.assertAlmostEqual(second[-1], whole[-1], delta=1)


def make_args(**overrides):
    args = argparse.Namespace(
        listen_only=False, headphones="spk:x", mic="mic:x", config=None,
        echo_delay_ms=None, out_mode="translate", in_mode="translate",
        confirm_processed_audio=False, confirm_original_audio=False,
        my_language="es", their_language="en", allow_cloud=False,
        vad_threshold=350, vad_silence_ms=400, show_captions=False,
        json_events=False, library=None, stream_captions=False, max_segment_ms=4000)
    for key, value in overrides.items():
        setattr(args, key, value)
    return args


class StartValidationTest(unittest.TestCase):
    def server(self):
        return FakeServer([("mic:x", bridge.JACK_PORT_IS_OUTPUT),
                           ("spk:x", bridge.JACK_PORT_IS_INPUT)])

    def test_missing_consent_fails_closed(self):
        with self.assertRaises(bridge.JackError) as caught:
            bridge.start(make_args(), server=self.server())
        self.assertIn("confirm-original-audio", str(caught.exception))

    def test_listen_mode_rejects_microphone(self):
        args = make_args(listen_only=True, mic=None, config=None,
                         confirm_original_audio=True)
        with self.assertRaises(bridge.JackError) as caught:
            bridge.start(args, server=self.server())
        self.assertIn("Listening mode", str(caught.exception))

    def test_monitor_sink_is_rejected(self):
        args = make_args(headphones="spk:monitor_FL", confirm_original_audio=True)
        with self.assertRaises(bridge.JackError) as caught:
            bridge.start(args, server=self.server())
        self.assertIn("non-monitor", str(caught.exception))

    def test_echo_delay_out_of_range_fails_closed(self):
        for delay in (500, -5):
            args = make_args(echo_delay_ms=delay, confirm_original_audio=True)
            with self.assertRaises(bridge.JackError) as caught:
                bridge.start(args, server=self.server())
            self.assertIn("0–400", str(caught.exception))

    def test_missing_speexdsp_fails_closed(self):
        args = make_args(echo_delay_ms=60, confirm_original_audio=True)
        with patch("voxbridge.echo.find_library", return_value=None):
            with self.assertRaises(bridge.JackError) as caught:
                bridge.start(args, server=self.server())
        self.assertIn("SpeexDSP", str(caught.exception))

    def test_vad_silence_out_of_range_fails_closed(self):
        for bad in (50, 1500):
            args = make_args(vad_silence_ms=bad, confirm_original_audio=True)
            with self.assertRaises(bridge.JackError) as caught:
                bridge.start(args, server=self.server())
            self.assertIn("100–1000", str(caught.exception))

    def test_max_segment_out_of_range_fails_closed(self):
        for bad in (100, 9000):
            args = make_args(max_segment_ms=bad, confirm_original_audio=True)
            with self.assertRaises(bridge.JackError) as caught:
                bridge.start(args, server=self.server())
            self.assertIn("160–8000", str(caught.exception))

    def test_echo_filter_is_wired_into_the_session_and_closed(self):
        from voxbridge.echo import AcousticFilter
        created = []

        class SpySession:
            play_names = ["voxbridge_x:out_call"]
            cap_names = ["voxbridge_x:cap_mic", "voxbridge_x:cap_remote"]

            def __init__(self, server, args, core, rate, echo=None):
                self.echo = echo
                created.append(self)

            def build(self):
                pass

            def run(self, processor=None):
                pass

        args = make_args(echo_delay_ms=60, confirm_original_audio=True)
        core = FakeCore()
        out = io.StringIO()
        with patch.object(bridge, "JackSession", SpySession):
            with redirect_stdout(out):
                self.assertEqual(bridge.start(args, server=self.server(), core=core), 0)
        spy = created[-1]
        self.assertIsInstance(spy.echo, AcousticFilter)
        self.assertIsNone(spy.echo.engine.state)  # closed by start()'s finally
        self.assertTrue(core.closed)


class FakeCore:
    """Core.route stub: records frames, returns scripted per-channel output."""

    def __init__(self, outs=(b"\x00\x00" * bridge.SAMPLES, b"\x00\x00" * bridge.SAMPLES)):
        self.routed = []
        self.outs = outs
        self.closed = False

    def route(self, ch, frame):
        self.routed.append((ch, frame))
        return self.outs[ch]

    def close(self):
        self.closed = True


class FakeEcho:
    """Records the AcousticFilter contract: capture(mic) / rendered(phone)."""

    def __init__(self):
        self.captured = []
        self.rendered_log = []
        self.closed = False

    def capture(self, frame):
        self.captured.append(frame)
        return b"\x11\x22" * bridge.SAMPLES

    def rendered(self, data):
        self.rendered_log.append(data)

    def close(self):
        self.closed = True


class CallbackServer:
    """Feeds scripted capture samples (popped per port_buffer call)."""

    def __init__(self, captures):
        self.captures = list(captures)
        self.written = []

    def port_buffer(self, port, nframes):
        if self.captures:
            return list(self.captures.pop(0))
        return [0] * nframes

    def write_buffer(self, port, samples):
        self.written.append((port, list(samples)))


class SessionEchoTest(unittest.TestCase):
    """The process callback's AEC contract, driven one period at a time."""

    def session(self, echo, core=None):
        core = core or FakeCore()
        server = CallbackServer([[300] * bridge.SAMPLES, [-20000] * bridge.SAMPLES])
        session = bridge.JackSession(server, make_args(), core, bridge.CORE_RATE,
                                     echo=echo)
        session.cap_ports = ["c0", "c1"]
        session.play_ports = ["p0", "p1"]
        session.cap_res = [bridge.Resampler(bridge.CORE_RATE, bridge.CORE_RATE)
                           for _ in session.cap_ports]
        session.play_res = [bridge.Resampler(bridge.CORE_RATE, bridge.CORE_RATE)
                            for _ in session.play_ports]
        session.cap_buf = [[] for _ in session.cap_ports]
        session.play_carry = [[] for _ in session.play_ports]
        session.backlog = [deque() for _ in session.cap_ports]
        return session, server, core

    def test_capture_frames_are_packed_as_little_endian_int16(self):
        # Regression: bytes() only accepts 0..255, but real audio is int16;
        # the silent dummy driver used to hide the crash on live signals.
        session, _server, core = self.session(None)
        session._callback(bridge.SAMPLES, None)
        self.assertIsNone(session.error)
        self.assertEqual(core.routed[0],
                         (0, struct.pack("<%dh" % bridge.SAMPLES, *([300] * bridge.SAMPLES))))

    def test_mic_is_cancelled_and_phone_playback_feeds_the_reference(self):
        outs = (b"\xAA" * bridge.FRAME_BYTES, b"\xBB" * bridge.FRAME_BYTES)
        echo = FakeEcho()
        session, server, core = self.session(echo, FakeCore(outs))
        session._callback(bridge.SAMPLES, None)
        self.assertIsNone(session.error)
        self.assertEqual(core.routed,
                         [(0, b"\x11\x22" * bridge.SAMPLES),
                          (1, struct.pack("<%dh" % bridge.SAMPLES, *([-20000] * bridge.SAMPLES)))])
        self.assertEqual(echo.captured,
                         [struct.pack("<%dh" % bridge.SAMPLES, *([300] * bridge.SAMPLES))])
        self.assertEqual(echo.rendered_log, [outs[1]])  # only the phone output feeds it
        self.assertEqual([port for port, _ in server.written], ["p0", "p1"])


@unittest.skipUnless(
    os.environ.get("VOXBRIDGE_JACK_LIVE_SESSION") == "1" and bridge.jack_available(),
    "live JACK session opt-in (avoid speaker feedback on real servers)")
class LiveSessionTest(unittest.TestCase):
    def run_session(self, extra):
        devices = bridge.discover()
        src = next((s["id"] for s in devices["sources"] if ":monitor" not in s["id"]), None)
        snk = next((s["id"] for s in devices["sinks"] if ":monitor" not in s["id"]), None)
        if not src or not snk:
            self.skipTest("sin puertos JACK disponibles")
        root = Path(__file__).resolve().parents[1]
        proc = subprocess.Popen(
            [sys.executable, "-m", "adapters.jack.bridge", "start",
             "--confirm-original-audio", "--mic", src, "--headphones", snk,
             "--json-events"] + extra,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(root))
        lines, deadline = [], time.monotonic() + 6
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if not line:
                break
            lines.append(line.strip())
            if line.startswith("ACTIVE"):
                break
        proc.terminate()
        rest = proc.stdout.read()
        err = proc.stderr.read()
        code = proc.wait(timeout=5)
        events = [json.loads(line[len("VB_EVENT "):]) for line in lines + rest.splitlines()
                  if line.startswith("VB_EVENT ")]
        return code, lines, err, rest, events

    def test_passthrough_session_lifecycle(self):
        code, lines, err, rest, events = self.run_session([])
        self.assertEqual(code, 0, err + rest)
        self.assertTrue(any(e.get("type") == "call_routes" and e.get("listen_only") is False
                            for e in events), events)
        self.assertTrue(any(line.startswith("ACTIVE") for line in lines))

    @unittest.skipUnless(find_library("speexdsp"), "SpeexDSP not installed")
    def test_echo_cancelled_session_lifecycle(self):
        code, lines, err, rest, _events = self.run_session(["--echo-delay-ms", "60"])
        self.assertEqual(code, 0, err + rest)
        self.assertTrue(any(line.startswith("ACTIVE") for line in lines))



@unittest.skipUnless(bridge.jack_available(), "no JACK server with port introspection")
class LiveConformanceTest(unittest.TestCase):
    def test_run_conformance_against_the_jack_bridge(self):
        run_conformance([sys.executable, "-m", "adapters.jack.bridge"])


if __name__ == "__main__":
    unittest.main()