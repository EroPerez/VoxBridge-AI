"""JACK backend (phase 1) contract tests, driven by a fake libjack server.

Live conformance (``run_conformance``) runs wherever a JACK server with a
usable libjack is reachable — PipeWire's JACK compatibility or jackd. The
bridge treats port names (what ``jack_get_ports`` returns) and port handles
(what ``jack_port_by_name`` resolves) as strictly separate things.
"""
import argparse
import io
import json
import os
import subprocess
import sys
import time
import unittest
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
        vad_threshold=350, show_captions=False, json_events=False, library=None)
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

    def test_echo_cancellation_deferred(self):
        args = make_args(echo_delay_ms=60, confirm_original_audio=True)
        with self.assertRaises(bridge.JackError) as caught:
            bridge.start(args, server=self.server())
        self.assertIn("phase 2b", str(caught.exception))


@unittest.skipUnless(
    os.environ.get("VOXBRIDGE_JACK_LIVE_SESSION") == "1" and bridge.jack_available(),
    "live JACK session opt-in (avoid speaker feedback on real servers)")
class LiveSessionTest(unittest.TestCase):
    def test_passthrough_session_lifecycle(self):
        devices = bridge.discover()
        src = next((s["id"] for s in devices["sources"] if ":monitor" not in s["id"]), None)
        snk = next((s["id"] for s in devices["sinks"] if ":monitor" not in s["id"]), None)
        if not src or not snk:
            self.skipTest("sin puertos JACK disponibles")
        root = Path(__file__).resolve().parents[1]
        proc = subprocess.Popen(
            [sys.executable, "-m", "adapters.jack.bridge", "start",
             "--confirm-original-audio", "--mic", src, "--headphones", snk,
             "--json-events"],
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
        self.assertEqual(code, 0, err + rest)
        events = [json.loads(line[len("VB_EVENT "):]) for line in lines + rest.splitlines()
                  if line.startswith("VB_EVENT ")]
        self.assertTrue(any(e.get("type") == "call_routes" and e.get("listen_only") is False
                            for e in events), events)
        self.assertTrue(any(line.startswith("ACTIVE") for line in lines))



@unittest.skipUnless(bridge.jack_available(), "no JACK server with port introspection")
class LiveConformanceTest(unittest.TestCase):
    def test_run_conformance_against_the_jack_bridge(self):
        run_conformance([sys.executable, "-m", "adapters.jack.bridge"])


if __name__ == "__main__":
    unittest.main()