import io
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

from tests.test_live_streaming import make_processor
from voxbridge.microphone import MicrophoneControl
from voxbridge.pipeline import Route
from voxbridge.playback import PlaybackQueue
from voxbridge.studio import Session


class MicrophoneTest(unittest.TestCase):
    def test_silence_blocks_raw_audio_and_preserves_incoming(self):
        frame = b"\x01\x00" * 320
        for mode in ("original", "captions", "translate", "normalize", "mute"):
            p = make_processor()
            p.routes = (Route("en", "en", mode) if mode != "translate"
                        else Route("es", "en", mode), Route("en", "es", "original"))
            p.acc[0].extend(frame)
            p.segmenters[0].feed(frame)
            p.set_microphone_muted(True)
            self.assertEqual(p.accept(0, frame), b"")
            self.assertEqual(p.accept(1, frame), frame)
            p.requests.put_nowait.assert_not_called()
            self.assertFalse(p.acc[0])
            self.assertFalse(p.segmenters[0].pre)
            p.set_microphone_muted(False)
            self.assertEqual(p.accept(0, frame), frame if mode in ("original", "captions") else b"")

    def test_old_synthesis_and_captions_cannot_return_after_unmute(self):
        p = make_processor(json_events=True)
        old = time.monotonic() - 1
        p.set_microphone_muted(True)
        p.set_microphone_muted(False)
        now = time.monotonic()
        for msg in (("text", 0, old, "private", "private", {}),
                    ("partial", 0, old, "private"),
                    ("chunk", 0, old, b"old"),
                    ("chunk", 1, now, b"incoming"),
                    ("chunk", 0, now, b"fresh")):
            p.results.put(msg)
        with patch("sys.stdout", new_callable=io.StringIO) as output:
            chunks = list(p.drain())
        self.assertEqual(chunks, [(1, b"incoming"), (0, b"fresh")])
        self.assertNotIn("private", output.getvalue())

    def test_acknowledgement_follows_buffer_clear(self):
        with patch.dict(os.environ, {"VOXBRIDGE_SESSION_CONTROL": ""}):
            control = MicrophoneControl()
        p = make_processor()
        pending = PlaybackQueue(4096)
        pending.extend(b"old")
        control.commands.put({"type": "microphone", "id": 3, "muted": True})
        def emitted(*args, **kwargs):
            self.assertEqual(len(pending), 0)
            self.assertTrue(p.microphone_muted)
            self.assertIn('"id": 3', args[0])
        with patch("builtins.print", side_effect=emitted):
            control.apply(p, pending.clear)

    def test_session_command_round_trip_over_private_child_pipe(self):
        # Actual pipe + reader + acknowledgement. No physical input is opened.
        child = subprocess.Popen([sys.executable, "-u", "-c",
            "import json,sys\nprint('ACTIVE: synthetic control test',flush=True)\n"
            "for line in sys.stdin:\n"
            " data=json.loads(line)\n"
            " print('VB_EVENT '+json.dumps(data),flush=True)\n"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        s = Session()
        s.child = child
        s.status = "active"
        s.operation = "start"
        s.mobile_id = "current-session"
        reader = threading.Thread(target=s.read, args=(child,), daemon=True)
        reader.start()
        try:
            for muted in (True, False, True):
                s.change_microphone({"session_id": s.mobile_id, "muted": muted})
                self.assertEqual(s.snapshot()["microphone_muted"], muted)
                self.assertFalse(s.snapshot()["microphone_pending"])
            for data in ({"session_id": "expired", "muted": False},
                         {"session_id": s.mobile_id, "muted": "false"}):
                with self.assertRaises(ValueError):
                    s.change_microphone(data)
            s.session_mode = "listen"
            with self.assertRaises(ValueError):
                s.change_microphone({"session_id": s.mobile_id, "muted": False})
        finally:
            child.terminate()
            child.wait(timeout=5)
            reader.join(5)
        self.assertFalse(s.snapshot()["microphone_muted"])


if __name__ == "__main__":
    unittest.main()
