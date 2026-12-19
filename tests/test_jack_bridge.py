"""JACK backend (phase 1) contract tests, driven by a fake libjack server.

Live conformance (``run_conformance``) runs wherever a JACK server with a
usable libjack is reachable — PipeWire's JACK compatibility or jackd. The
bridge treats port names (what ``jack_get_ports`` returns) and port handles
(what ``jack_port_by_name`` resolves) as strictly separate things.
"""
import io
import json
import subprocess
import sys
import unittest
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
        lib.jack_client_open = FakeFunc(None)
        lib.jack_get_ports = FakeFunc(None)
        lib.jack_port_by_name = FakeFunc(None)
        lib.jack_port_name = FakeFunc(None)
        lib.jack_port_flags = FakeFunc(0)
        lib.jack_client_close = FakeFunc(0)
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

    def test_start_is_phase_two_and_fails_closed(self):
        err = io.StringIO()
        with redirect_stderr(err):
            code = bridge.main(["start", "--config", "x.json"])
        self.assertEqual(code, 1)
        self.assertIn("fase 2", err.getvalue())


@unittest.skipUnless(bridge.jack_available(), "no JACK server with port introspection")
class LiveConformanceTest(unittest.TestCase):
    def test_run_conformance_against_the_jack_bridge(self):
        run_conformance([sys.executable, "-m", "adapters.jack.bridge"])


if __name__ == "__main__":
    unittest.main()