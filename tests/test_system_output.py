"""Cross-platform default-output contract, driven by a fake adapter.

No real sound settings are touched: the platform controller is replaced by an
in-memory double, mirroring how tests/test_session_output.py fakes pactl for
the Linux adapter.
"""
import sys
import unittest
from unittest.mock import Mock, patch

from voxbridge import system_output
from voxbridge.studio import Session


class FakeOutput:
    platform = "fake"
    supports_input = True

    def __init__(self, fail_set=False, fail_input=False):
        self.default_in = "orig_mic"
        self.fail_input = fail_input
        self.default = "orig"
        self.calls = []
        self.fail_set = fail_set

    def current(self):
        self.calls.append(("current",))
        return self.default

    def verify(self, name, virtual=False):
        self.calls.append(("verify", name, virtual))

    def current_input(self):
        return self.default_in

    def verify_input(self, name, virtual=False):
        self.calls.append(("verify_in", name, virtual))

    def set_default_input(self, name):
        self.calls.append(("set_in", name))
        if self.fail_input:
            raise RuntimeError("boom")
        self.default_in = name

    def set_default(self, name):
        self.calls.append(("set", name))
        if self.fail_set:
            raise RuntimeError("boom")
        self.default = name


def make_session(**overrides):
    session = Session()
    session.status = "active"
    session.session_mode = "listen"
    session.operation = "start"
    session.child = Mock()
    session.child.poll.return_value = None
    session.call_routes = {"speaker": "vox_out", "listen_only": True, "microphone": None}
    for key, value in overrides.items():
        setattr(session, key, value)
    return session


class SystemOutputFlowTest(unittest.TestCase):
    def request(self, enable=True, **extra):
        return dict(speaker="vox_out", enable=enable, consent=True, **extra)

    def test_enable_routes_through_the_controller(self):
        fake = FakeOutput()
        session = make_session()
        with patch("voxbridge.system_output.controller", return_value=fake):
            session.change_output(self.request())
        self.assertEqual(fake.default, "vox_out")
        self.assertIn(("verify", "orig", False), fake.calls)
        self.assertIn(("verify", "vox_out", True), fake.calls)
        self.assertIn(("set", "vox_out"), fake.calls)
        self.assertTrue(session.snapshot()["temporary_output"])

    def test_restore_is_explicit_and_idempotent(self):
        fake = FakeOutput()
        session = make_session()
        with patch("voxbridge.system_output.controller", return_value=fake):
            session.change_output(self.request())
            session.change_output(self.request(enable=False))
            session.change_output(self.request(enable=False))
        self.assertEqual(fake.default, "orig")
        self.assertEqual([c for c in fake.calls if c[0] == "set"],
                         [("set", "vox_out"), ("set", "orig")])
        self.assertFalse(session.snapshot()["temporary_output"])

    def test_failed_change_rolls_back_and_clears_state(self):
        fake = FakeOutput(fail_set=True)
        session = make_session()
        with patch("voxbridge.system_output.controller", return_value=fake):
            with self.assertRaises(RuntimeError):
                session.change_output(self.request())
        self.assertFalse(session.snapshot()["temporary_output"])

    def test_later_user_change_is_respected_on_restore(self):
        fake = FakeOutput()
        session = make_session()
        with patch("voxbridge.system_output.controller", return_value=fake):
            session.change_output(self.request())
            fake.default = "bluez.headset"  # the user picked another output
            session.change_output(self.request(enable=False))
        self.assertEqual(fake.default, "bluez.headset")
        self.assertNotIn(("set", "orig"), fake.calls)

    def test_unavailable_platform_raises_actionable_error(self):
        session = make_session()
        with patch("voxbridge.system_output.controller",
                   side_effect=system_output.OutputUnavailable("motivo claro")):
            with self.assertRaises(ValueError) as caught:
                session.change_output(self.request())
        self.assertIn("motivo claro", str(caught.exception))

    def test_session_gates_still_apply(self):
        fake = FakeOutput()
        with patch("voxbridge.system_output.controller", return_value=fake):
            with self.assertRaises(ValueError):
                make_session(session_mode="call").change_output(self.request())
            with self.assertRaises(ValueError):
                make_session().change_output(dict(self.request(), consent=False))
            with self.assertRaises(ValueError):
                make_session().change_output(dict(self.request(), speaker="otro"))
        self.assertEqual(fake.calls, [])


class CallSessionOutputTest(unittest.TestCase):
    def session(self):
        return make_session(session_mode="call",
                            call_routes={"speaker": "vox_out", "microphone": "vox_mic", "listen_only": False})

    def request(self, enable=True, **extra):
        return dict(speaker="vox_out", microphone="vox_mic", enable=enable, consent=True, **extra)

    def test_call_session_steers_output_and_input_and_restores_both(self):
        fake = FakeOutput()
        session = self.session()
        with patch("voxbridge.system_output.controller", return_value=fake):
            session.change_output(self.request())
            self.assertEqual((fake.default, fake.default_in), ("vox_out", "vox_mic"))
            self.assertTrue(session.snapshot()["temporary_output"])
            session.change_output(self.request(enable=False))
        self.assertEqual((fake.default, fake.default_in), ("orig", "orig_mic"))
        self.assertFalse(session.snapshot()["temporary_output"])

    def test_failed_input_change_rolls_back_the_output_too(self):
        fake = FakeOutput(fail_input=True)
        session = self.session()
        with patch("voxbridge.system_output.controller", return_value=fake):
            with self.assertRaises(RuntimeError):
                session.change_output(self.request())
        self.assertEqual((fake.default, fake.default_in), ("orig", "orig_mic"))
        self.assertFalse(session.snapshot()["temporary_output"])

    def test_user_changed_microphone_is_respected(self):
        fake = FakeOutput()
        session = self.session()
        with patch("voxbridge.system_output.controller", return_value=fake):
            session.change_output(self.request())
            fake.default_in = "usb_mic"
            session.change_output(self.request(enable=False))
        self.assertEqual(fake.default_in, "usb_mic")
        self.assertEqual(fake.default, "orig")

    def test_call_requires_the_session_microphone_and_input_support(self):
        fake = FakeOutput()
        with patch("voxbridge.system_output.controller", return_value=fake):
            with self.assertRaises(ValueError):
                self.session().change_output(dict(self.request(), microphone="otro"))
            with self.assertRaises(ValueError):
                self.session().change_output({k: v for k, v in self.request().items() if k != "microphone"})
            fake.supports_input = False
            with self.assertRaises(ValueError):
                self.session().change_output(self.request())
        self.assertEqual(fake.calls, [])

    def test_listen_session_never_touches_the_input(self):
        fake = FakeOutput()
        session = make_session()
        with patch("voxbridge.system_output.controller", return_value=fake):
            session.change_output(dict(speaker="vox_out", enable=True, consent=True))
        self.assertEqual(fake.default_in, "orig_mic")
        self.assertFalse([c for c in fake.calls if c[0] in ("set_in", "verify_in")])


class LinuxDefaultConfirmationTest(unittest.TestCase):
    def output(self, command):
        output = system_output.LinuxOutput.__new__(system_output.LinuxOutput)
        output.pulse = Mock()
        output.pulse.command.side_effect = command
        return output

    def test_delayed_input_and_output_changes_and_restoration(self):
        for kind, setter in (("source", "set_default_input"), ("sink", "set_default")):
            with self.subTest(kind=kind):
                output = self.output(["", "original", "target", "", "target", "original"])
                with patch("voxbridge.system_output.time.sleep") as pause:
                    getattr(output, setter)("target")
                    getattr(output, setter)("original")
                self.assertEqual(pause.call_count, 2)
                writes = [c.args for c in output.pulse.command.call_args_list
                          if c.args[0].startswith("set-")]
                self.assertEqual(writes, [("set-default-" + kind, "target"),
                                          ("set-default-" + kind, "original")])

    def test_unconfirmed_change_times_out_without_reissuing_write(self):
        output = self.output(lambda *args: "" if args[0].startswith("set-") else "original")
        with patch("voxbridge.system_output.time.monotonic", side_effect=[0, 0, 2]), \
             patch("voxbridge.system_output.time.sleep") as pause:
            with self.assertRaisesRegex(system_output.OutputUnavailable, "micrófono"):
                output.set_default_input("target")
        pause.assert_called_once_with(.05)
        self.assertEqual(sum(c.args[0].startswith("set-")
                             for c in output.pulse.command.call_args_list), 1)

    def test_missing_device_error_is_not_retried(self):
        output = self.output(RuntimeError("No such entity"))
        with patch("voxbridge.system_output.time.sleep") as pause:
            with self.assertRaisesRegex(RuntimeError, "No such entity"):
                output.set_default_input("missing")
        pause.assert_not_called()
        output.pulse.command.assert_called_once_with("set-default-source", "missing")


class FakePulse:
    """In-memory pactl: sink-inputs and source-outputs that can be moved."""

    def __init__(self):
        self.streams = {
            "sink-inputs": [
                {"index": 1, "sink": 10, "properties": {"application.name": "Zoom", "media.name": "playback"}},
                {"index": 2, "sink": 10, "properties": {"application.name": "Spotify"}},
                {"index": 3, "sink": 10, "properties": {"application.name": "VoxBridge", "media.name": "voxbridge_ab_listen_remote"}},
            ],
            "source-outputs": [
                {"index": 7, "source": 20, "properties": {"application.name": "Zoom"}},
            ],
        }
        self.endpoints = {"sinks": {"vox_out": 50}, "sources": {"vox_mic": 60}}
        self.commands = []

    def listing(self, kind):
        return [dict(s) for s in self.streams[kind]]

    def index(self, group, name):
        return self.endpoints[group][name]

    def command(self, *args):
        self.commands.append(args)
        kind = "sink-inputs" if args[0] == "move-sink-input" else "source-outputs"
        field = "sink" if kind == "sink-inputs" else "source"
        group = "sinks" if kind == "sink-inputs" else "sources"
        dest = args[2]
        dest = self.endpoints[group][dest] if dest in self.endpoints[group] else int(dest)
        for stream in self.streams[kind]:
            if stream["index"] == int(args[1]):
                stream[field] = dest
        return ""


def linux_output(pulse):
    output = object.__new__(system_output.LinuxOutput)
    output.pulse = pulse
    return output


class AppRoutingTest(unittest.TestCase):
    def test_lists_apps_without_voxbridge_streams(self):
        apps = linux_output(FakePulse()).apps()
        self.assertEqual([a["name"] for a in apps], ["Spotify", "Zoom"])
        zoom = next(a for a in apps if a["name"] == "Zoom")
        self.assertEqual((zoom["playback"], zoom["capture"]), (1, 1))

    def test_moves_only_the_chosen_app_and_restores_it(self):
        pulse = FakePulse()
        output = linux_output(pulse)
        moved = output.move_app("Zoom", "vox_out", "vox_mic")
        self.assertEqual(len(moved), 2)
        sinks = {s["index"]: s["sink"] for s in pulse.streams["sink-inputs"]}
        self.assertEqual(sinks, {1: 50, 2: 10, 3: 10})
        self.assertEqual(pulse.streams["source-outputs"][0]["source"], 60)
        output.restore_apps(moved)
        self.assertEqual(pulse.streams["sink-inputs"][0]["sink"], 10)
        self.assertEqual(pulse.streams["source-outputs"][0]["source"], 20)

    def test_restore_respects_a_stream_the_user_moved_again(self):
        pulse = FakePulse()
        output = linux_output(pulse)
        moved = output.move_app("Zoom", "vox_out", "vox_mic")
        pulse.streams["sink-inputs"][0]["sink"] = 99
        output.restore_apps(moved)
        self.assertEqual(pulse.streams["sink-inputs"][0]["sink"], 99)


class AppSessionTest(unittest.TestCase):
    def session(self):
        return make_session(session_mode="call",
                            call_routes={"speaker": "vox_out", "microphone": "vox_mic", "listen_only": False})

    def request(self, enable=True, **extra):
        return dict(speaker="vox_out", microphone="vox_mic", app="Zoom", enable=enable, consent=True, **extra)

    def controller(self):
        pulse = FakePulse()
        return pulse, linux_output(pulse)

    def test_route_and_restore_through_the_session(self):
        pulse, output = self.controller()
        session = self.session()
        with patch("voxbridge.system_output.controller", return_value=output):
            session.change_apps(self.request())
            self.assertEqual(session.snapshot()["routed_app"], "Zoom")
            self.assertTrue(session.snapshot()["temporary_output"])
            session.change_apps(self.request(enable=False))
        self.assertEqual(session.snapshot()["routed_app"], "")
        self.assertEqual(pulse.streams["sink-inputs"][0]["sink"], 10)

    def test_stopping_the_session_returns_the_app(self):
        pulse, output = self.controller()
        session = self.session()
        with patch("voxbridge.system_output.controller", return_value=output):
            session.change_apps(self.request())
            session.restore_output(closing=True)
        self.assertEqual(pulse.streams["sink-inputs"][0]["sink"], 10)
        self.assertFalse(session.snapshot()["temporary_output"])

    def test_app_without_open_audio_is_reported(self):
        _, output = self.controller()
        with patch("voxbridge.system_output.controller", return_value=output):
            with self.assertRaises(ValueError) as caught:
                self.session().change_apps(dict(self.request(), app="Firefox"))
        self.assertIn("no tiene audio abierto", str(caught.exception))

    def test_gates_and_consent(self):
        _, output = self.controller()
        with patch("voxbridge.system_output.controller", return_value=output):
            with self.assertRaises(ValueError):
                make_session().change_apps(self.request())  # listen session
            with self.assertRaises(ValueError):
                self.session().change_apps(dict(self.request(), consent=False))
            with self.assertRaises(ValueError):
                self.session().change_apps(dict(self.request(), microphone="otro"))

    def test_system_defaults_and_single_app_are_mutually_exclusive(self):
        pulse, output = self.controller()
        fake = FakeOutput()
        session = self.session()
        with patch("voxbridge.system_output.controller", return_value=output):
            session.change_apps(self.request())
        with patch("voxbridge.system_output.controller", return_value=fake):
            with self.assertRaises(ValueError):
                session.change_output(dict(speaker="vox_out", microphone="vox_mic", enable=True, consent=True))
        self.assertEqual(fake.calls, [])


class AdapterContractTest(unittest.TestCase):
    def test_every_adapter_exposes_the_contract(self):
        for adapter in (system_output.LinuxOutput, system_output.WindowsOutput,
                        system_output.MacOutput):
            for method in ("current", "verify", "set_default",
                           "current_input", "verify_input", "set_default_input"):
                self.assertTrue(callable(getattr(adapter, method, None)), adapter)

    def test_capability_reports_shape_and_fails_closed(self):
        result = system_output.capability()
        self.assertIsInstance(result, dict)
        self.assertIsInstance(result["available"], bool)
        self.assertIsInstance(result["reason"], str)
        if not result["available"]:
            self.assertTrue(result["reason"].strip())

    @unittest.skipUnless(sys.platform.startswith("linux"), "guarded imports here")
    def test_unvalidated_adapters_fail_closed_without_their_libraries(self):
        # pycaw and CoreAudio are absent on a plain Linux host: constructing
        # the experimental adapters must raise OutputUnavailable, never crash.
        for adapter in (system_output.WindowsOutput, system_output.MacOutput):
            with self.subTest(adapter=adapter.__name__):
                with self.assertRaises(system_output.OutputUnavailable):
                    adapter()

    def test_validated_platforms_drive_the_gate(self):
        # Windows/macOS stay off until real-hardware validation (F1-02/F1-03).
        self.assertEqual(system_output.VALIDATED, ("linux",))


if __name__ == "__main__":
    unittest.main()
