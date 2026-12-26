"""Session-private microphone control; stdin carries commands, never speech."""
import json
import os
import queue
import sys
import threading


class MicrophoneControl:
    def __init__(self):
        self.muted = False
        self.commands = queue.Queue(maxsize=16)
        if os.environ.get("VOXBRIDGE_SESSION_CONTROL") == "1":
            threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        while True:
            line = sys.stdin.readline(1024)
            if not line:
                return
            try:
                data = json.loads(line)
                if (isinstance(data, dict) and data.get("type") == "microphone"
                        and type(data.get("muted")) is bool
                        and type(data.get("id")) is int):
                    self.commands.put(data)
            except (ValueError, TypeError):
                continue

    def apply(self, processor, clear):
        """Only the audio loop applies changes and acknowledges cleared buffers."""
        while True:
            try:
                data = self.commands.get_nowait()
            except queue.Empty:
                return
            self.muted = data["muted"]
            if processor is not None:
                processor.set_microphone_muted(self.muted)
            clear()
            print("VB_EVENT " + json.dumps({"type": "microphone", "id": data["id"],
                                           "muted": self.muted}), flush=True)
