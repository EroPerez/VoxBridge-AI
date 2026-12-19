"""JACK backend (phase 1) contract tests, driven by a fake libjack server.

Live conformance (``run_conformance``) runs only where a JACK server with
working port introspection exists; PipeWire's libjack builds whose
``jack_port_name`` resolves nothing fail closed and skip here.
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
    """JackServer surface: scripted ports as (full_name, flags)."""

    def __init__(self, ports, names=None, fail_open=False):
        self.table = ports
        self.names = names or {name: name for name, _ in ports}
        self.fail_open = fail_open
        self.closed = []

    def open(self, name):
        if self.fail_open:
            raise bridge.JackError("No hay servidor JACK accesible (estado 512).")
        return "client"

    def ports(self, client):
        return [name for name, _ in self.table]

    def name(self, port):
        return self.names.get(port)

    def flags(self, port):
        return dict(self.table)[port]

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

    def test_server_without_introspection_fails_closed(self):
        server = FakeServer([("Some:port", bridge.JACK_PORT_IS_OUTPUT)],
                            names={"Some:port": None})
        with self.assertRaises(bridge.JackError) as caught:
            bridge.discover(server)
        self.assertIn("introspección", str(caught.exception))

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