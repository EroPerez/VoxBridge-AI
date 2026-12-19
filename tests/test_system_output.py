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

    def __init__(self, fail_set=False):
        self.default = "orig"
        self.calls = []
        self.fail_set = fail_set

    def current(self):
        self.calls.append(("current",))
        return self.default

    def verify(self, name, virtual=False):
        self.calls.append(("verify", name, virtual))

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


class AdapterContractTest(unittest.TestCase):
    def test_every_adapter_exposes_the_contract(self):
        for adapter in (system_output.LinuxOutput, system_output.WindowsOutput,
                        system_output.MacOutput):
            for method in ("current", "verify", "set_default"):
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