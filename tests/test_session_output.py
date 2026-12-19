"""Session-scoped output routing without changing the test host's sound settings."""
import sys
import unittest
from unittest.mock import Mock, patch

from voxbridge.studio import Session


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux playback routing")
class SessionOutputTest(unittest.TestCase):
    def setUp(self):
        self.target = "voxbridge_" + "a" * 32 + "_call_audio"
        self.original = self.default = "alsa_output.hdmi"
        self.writes = []
        self.session = Session()
        self.session.status = "active"
        self.session.session_mode = "listen"
        self.session.operation = "start"
        self.session.child = Mock()
        self.session.child.poll.return_value = None
        self.session.call_routes = {"speaker": self.target, "listen_only": True, "microphone": None}
        self.request = dict(speaker=self.target, enable=True, consent=True)
        for name, value in (("local_server", "unix:test"), ("shutil.which", "/bin/test")):
            patcher = patch("adapters.linux.bridge." + name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch("adapters.linux.bridge.Pulse.command", side_effect=self.command)
        self.commands = patcher.start()
        self.addCleanup(patcher.stop)

    def command(self, *args):
        if args == ("get-default-sink",):
            return self.default
        if args == ("--format=json", "list", "sinks"):
            return '[{"name":"%s","index":1},{"name":"%s","index":2}]' % (self.original, self.target)
        if args[0] == "set-default-sink":
            self.default = args[1]
            self.writes.append(self.default)
            return ""
        self.fail(args)

    def test_explicit_and_idempotent_restore(self):
        self.session.change_output(self.request)
        self.assertTrue(self.session.snapshot()["temporary_output"])
        for _ in range(2):
            self.session.change_output(dict(self.request, enable=False))
        self.assertEqual(self.writes, [self.target, self.original])
        self.assertFalse(self.session.snapshot()["temporary_output"])

    def test_watchdog_restores_before_shutdown(self):
        self.session.change_output(self.request)
        self.session.last_contact = -100
        self.session.watchdog()
        self.assertEqual(self.writes, [self.target, self.original])
        self.session.child.send_signal.assert_called_once()

    def test_respect_manual_switch(self):
        self.session.change_output(self.request)
        self.default = "bluez_output.headset"
        self.session.stop()
        self.assertEqual(self.writes, [self.target])

    def test_disconnect_does_not_prevent_stop(self):
        self.session.change_output(self.request)
        self.commands.side_effect = OSError("offline")
        self.session.stop()
        self.session.child.send_signal.assert_called_once()
        self.assertIn("default_output_error", [e.get("code") for e in self.session.events])

    def test_reject_stale_or_unauthorized_requests(self):
        for change in ({"consent": False}, {"speaker": "another_sink"}, {"enable": "yes"}):
            with self.assertRaises(ValueError):
                self.session.change_output(dict(self.request, **change))
        for field, value in (("status", "idle"), ("session_mode", "call"), ("child", None)):
            with patch.object(self.session, field, value), self.assertRaises(ValueError):
                self.session.change_output(self.request)
        self.commands.assert_not_called()
