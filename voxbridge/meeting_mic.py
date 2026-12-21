"""One explicit translated microphone per Linux signaling host."""
import asyncio
import base64
import contextlib
import json
import shlex
import sys
from aiohttp import web, WSMsgType
from .mobile_inference import MAX_REQUEST, parse_phrase


class CableOutput:
    """A user-selected, already installed virtual cable. No default-device fallback."""

    def __init__(self, identifier, label):
        self.identifier = identifier
        self.label = label
        self.stream = None

    def open(self):
        if sys.platform == "win32":
            from .runtime import resources
            self.binary = resources() / "build" / "voxbridge-wasapi.exe"
            if not self.binary.is_file() or not self.identifier:
                raise RuntimeError("Missing Windows audio adapter or output")
        elif sys.platform == "darwin":
            import sounddevice as sd
            index = int(self.identifier)
            info = sd.query_devices(index, "output")
            if index < 0 or info["name"] != self.label or sd.query_hostapis(info["hostapi"])["name"] != "Core Audio":
                raise RuntimeError("CoreAudio cable changed")
            self.stream = sd.RawOutputStream(device=index, samplerate=16000, channels=1, dtype="int16")
        else:
            raise RuntimeError("Unsupported cable platform")

    async def play(self, pcm):
        if self.stream is not None:
            stream = self.stream
            try:
                await asyncio.to_thread(stream.start)
                for pos in range(0, len(pcm), 640):
                    await asyncio.to_thread(stream.write, pcm[pos:pos+640])
                await asyncio.to_thread(stream.stop)
            except BaseException:
                await asyncio.to_thread(stream.abort)
                raise
            return
        proc = await asyncio.create_subprocess_exec(str(self.binary), "meeting-output", self.identifier,
                                                    stdin=asyncio.subprocess.PIPE)
        try:
            await asyncio.wait_for(proc.communicate(pcm), len(pcm)/32000 + 4)
            if proc.returncode:
                raise RuntimeError("Selected WASAPI output unavailable")
        finally:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()

    def close(self):
        if self.stream is not None:
            self.stream.close()
            self.stream = None


class MeetingMic:
    """Expose a remapped source so clients that hide sink monitors can find it."""
    def __init__(self):
        if sys.platform != "linux":
            raise RuntimeError("The virtual meeting microphone requires Linux")
        from adapters.linux.bridge import Pulse, local_server
        self.pulse = Pulse(local_server())
        self.module = None

    def open(self):
        self.sink = self.pulse.virtual_sink("meeting")
        self.name = self.pulse.prefix + "_translated"
        value = self.pulse.command("load-module", "module-remap-source",
                                   "master=" + self.sink + ".monitor",
                                   "source_name=" + self.name,
                                   "source_properties=device.description=VoxBridge_Translated",
                                   "channels=1", "channel_map=mono").strip()
        if not value.isdigit():
            raise RuntimeError("Invalid remap module ID")
        self.module = value
        self.source_index = self.pulse.index("sources", self.name)
        self.sink_index = self.pulse.index("sinks", self.sink)
        print("Meeting input: VoxBridge_Translated (" + self.name + ")", flush=True)

    def verify(self):
        if (self.pulse.index("sources", self.name) != self.source_index or
                self.pulse.index("sinks", self.sink) != self.sink_index):
            raise RuntimeError("Meeting devices changed")

    async def play(self, pcm):
        await asyncio.to_thread(self.verify)
        proc = await asyncio.create_subprocess_exec(
            "pacat", "--server=" + self.pulse.server, "--device=" + self.sink,
            "--raw", "--format=s16le", "--rate=16000", "--channels=1",
            "--latency-msec=40", "--client-name=VoxBridge",
            "--property=node.dont-reconnect=true", "--property=node.dont-fallback=true",
            "--property=node.dont-move=true", stdin=asyncio.subprocess.PIPE)
        try:
            await asyncio.wait_for(proc.communicate(pcm), len(pcm)/32000 + 4)
            if proc.returncode:
                raise RuntimeError("Virtual microphone unavailable")
        finally:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()

    def close(self):
        try:
            if self.module is not None:
                rows = [r for r in self.pulse.module_rows()
                        if r[0] == self.module and r[1] == "module-remap-source"]
                if len(rows) == 1 and ("source_name=" + self.name in shlex.split(rows[0][2])
                        or any(s.get("name") == self.name and str(s.get("owner_module")) == self.module
                               for s in self.pulse.listing("sources"))):
                    self.pulse.command("unload-module", self.module)
                self.module = None
        finally:
            self.pulse.close()


async def _phrase(service, ws, message, expires, extra=False):
    route, pcm = parse_phrase(json.loads(message))
    if route.mode not in ("translate", "normalize"):
        raise ValueError("Only synthesized speech is permitted")
    job = asyncio.create_task((service.extra if extra else service.inference).run(route, pcm))
    try:
        result = await asyncio.shield(job)
    except asyncio.CancelledError:
        # Stopping the phone must not terminate the shared model worker.
        job.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)
        raise
    if ws.closed or service.clock() >= expires:
        return
    audio = base64.b64decode(result["pcm"], validate=True)
    if audio:
        if len(audio) > 800000 or len(audio) % 2:
            raise ValueError("Invalid synthesized audio")
        await service.meeting_mic.play(audio)
    if not ws.closed:
        await ws.send_json({"original":result["original"], "translated":result["translated"]})


async def connect_mic(service, request):
    """The pass cannot join an RTC room or upload audio to a listener."""
    room_id = request.match_info["room"]
    room = service.rooms.get(room_id)
    if (service.meeting_mic is None or service.inference is None or not room
            or set(room.tokens) != {"mic"} or room.expires <= service.clock()
            or "vb.consent" not in request.headers.get("Sec-WebSocket-Protocol","").replace(" ","").split(",")
            or not service.peer_authorized(request, room.tokens["mic"])):
        raise web.HTTPForbidden()
    if service.mic_active:
        raise web.HTTPConflict()
    service.mic_active = True
    ws = web.WebSocketResponse(protocols=("voxbridge.v1",), max_msg_size=MAX_REQUEST,
                               heartbeat=6, compress=False)
    task = None
    try:
        await ws.prepare(request)
        if service.rooms.get(room_id) is not room or service.clock() >= room.expires:
            await ws.close(code=1008)
            return ws
        room.sockets["mic"] = ws
        await ws.send_json({"ready":True})
        async for message in ws:
            if service.rooms.get(room_id) is not room or message.type != WSMsgType.TEXT or service.clock() >= room.expires or (task and not task.done()):
                break
            async def process(data):
                try:
                    await _phrase(service, ws, data, room.expires, room.extra)
                except Exception:
                    await ws.close(code=1011, message=b"Meeting audio unavailable")
            task = asyncio.create_task(process(message.data))
    finally:
        room.sockets.pop("mic", None)
        try:
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            await ws.close()
        finally:
            service.mic_active = False
    return ws
