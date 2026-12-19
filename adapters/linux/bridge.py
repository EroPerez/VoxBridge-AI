#!/usr/bin/env python3
"""Explicit, local PipeWire-Pulse duplex audio bridge (experimental)."""
import argparse
import ctypes as C
import json
import os
from pathlib import Path
import re
import selectors
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import time
import uuid

RATE = 16000
SAMPLES = 320
FRAME_BYTES = 640
MAX_PENDING = FRAME_BYTES * 8
NAME = re.compile(r"[A-Za-z0-9_.-]{1,128}\Z")
# PipeWire also exposes BlueZ hardware names with colon-separated addresses.
DEVICE_NAME = re.compile(r"[A-Za-z0-9_.:-]{1,128}\Z")
# pactl JSON reports unset descriptions as the literal string "(null)".
PLACEHOLDER_DESCRIPTION = {"", "(null)", "null", "n/a", "none"}
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path: sys.path.insert(0,str(ROOT))

from voxbridge.runtime import resources, external_env

class BridgeError(RuntimeError):
    pass

class Frame(C.Structure):
    _fields_ = [("generation", C.c_uint64), ("sequence", C.c_uint64),
                ("channel", C.c_int), ("pcm", C.c_int16 * SAMPLES)]

class Core:
    def __init__(self, path):
        self.lib = C.CDLL(str(path))
        e = C.c_void_p
        declarations = {
            "vb_create": ([C.c_uint32], e), "vb_destroy": ([e], None),
            "vb_start": ([e], C.c_int), "vb_stop": ([e], C.c_int),
            "vb_set_mode": ([e, C.c_int, C.c_int], C.c_int),
            "vb_capture": ([e,C.c_int,C.POINTER(C.c_int16),C.c_uint32],C.c_int),
            "vb_take_input": ([e,C.c_int,C.POINTER(Frame)],C.c_int),
            "vb_render": ([e,C.c_int,C.POINTER(Frame)],C.c_int),
        }
        for name, (args, result) in declarations.items():
            fn = getattr(self.lib, name); fn.argtypes = args; fn.restype = result
        self.handle = self.lib.vb_create(8)
        if not self.handle:
            raise BridgeError("Cannot create PCM core")
        try:
            self.check(self.lib.vb_start(self.handle))
            for ch in (0,1): self.check(self.lib.vb_set_mode(self.handle,ch,1))
        except BaseException:
            self.close()
            raise

    @staticmethod
    def check(code):
        if code != 0:
            raise BridgeError(f"PCM core returned {code}")

    def route(self, ch, payload):
        if ch not in (0,1) or len(payload) != FRAME_BYTES:
            raise BridgeError("Invalid PCM frame")
        samples = (C.c_int16*SAMPLES).from_buffer_copy(payload)
        inp, out = Frame(), Frame()
        self.check(self.lib.vb_capture(self.handle,ch,samples,SAMPLES))
        self.check(self.lib.vb_take_input(self.handle,ch,C.byref(inp)))
        self.check(self.lib.vb_render(self.handle,ch,C.byref(out)))
        if out.channel != ch or out.sequence != inp.sequence:
            raise BridgeError("Audio core route mismatch")
        return bytes(out.pcm)

    def close(self):
        if self.handle:
            self.lib.vb_stop(self.handle)
            self.lib.vb_destroy(self.handle)
            self.handle = None

def local_server():
    # Ignore PULSE_SERVER and refuse TCP/remote connections.
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", "/run/user/"+str(os.getuid())))
    if not runtime.is_absolute():
        raise BridgeError("Invalid local runtime directory")
    try:
        info=runtime.lstat()
    except OSError as exc:
        raise BridgeError("Local runtime directory unavailable") from exc
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:
        raise BridgeError("Local runtime directory must be private and user-owned")
    socket = runtime / "pulse/native"
    try:
        info = socket.stat()
    except OSError as exc:
        raise BridgeError(f"Local PulseAudio socket unavailable: {socket}") from exc
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise BridgeError("PulseAudio endpoint is not a user-owned Unix socket")
    return "unix:" + str(socket)

class Pulse:
    GRACE_S = 3.0  # bounded grace for transient route churn before fail-closed

    def __init__(self, server):
        self.server = server
        self.modules = []
        self.children = []
        self.misses = {}
        self.prefix = "voxbridge_" + uuid.uuid4().hex
        for cmd in ("pactl","parec","pacat"):
            if not shutil.which(cmd):
                raise BridgeError(f"Missing dependency: {cmd}")

    def command(self, *args):
        r = subprocess.run(["pactl", "--server", self.server, *args],
                           capture_output=True,text=True,timeout=3,check=False,env=external_env())
        if r.returncode:
            raise BridgeError(f"pactl {args[0]} failed: {r.stderr.strip()[:300]}")
        return r.stdout

    def listing(self, kind):
        data = json.loads(self.command("--format=json","list",kind))
        if not isinstance(data,list):
            raise BridgeError("Invalid pactl response")
        return data

    def devices(self):
        result = {}
        for group, singular in (("sources", "source"), ("sinks", "sink")):
            try:
                default = self.command("get-default-"+singular).strip()
            except (BridgeError, subprocess.SubprocessError):
                default = ""
            devices = []
            for item in self.listing(group):
                name = item.get("name", "")
                if not DEVICE_NAME.fullmatch(name) or name.startswith(("-", "voxbridge_")):
                    continue
                if group == "sources" and (name.endswith(".monitor") or
                    item.get("monitor_of_sink") not in (None, 4294967295, "4294967295", "n/a")):
                    continue
                props = item.get("properties") or {}
                desc = next((candidate for candidate in (item.get("description"),
                             props.get("device.description"), props.get("node.description"), name)
                             if str(candidate or "").strip().lower() not in PLACEHOLDER_DESCRIPTION), name)
                devices.append({"id":name,"name":str(desc),"default":name==default,
                                "state":str(item.get("state","")).upper(),
                                "muted":item.get("mute") is True,
                                "kind":"bluetooth" if name.startswith("bluez_") else "audio"})
            result[group] = devices
        return result

    def device(self, kind, name):
        if not DEVICE_NAME.fullmatch(name) or name.startswith(("-", "voxbridge_")):
            raise BridgeError("Select an explicit non-VoxBridge device name")
        found = [x for x in self.listing(kind) if x.get("name") == name]
        if len(found) != 1:
            raise BridgeError(f"Unknown or ambiguous {kind} device: {name}")
        if kind == "sources" and (name.endswith(".monitor") or
              (found[0].get("monitor_of_sink") not in (None,4294967295,"4294967295","n/a"))):
            raise BridgeError("Microphone cannot be a playback monitor")
        return found[0]["index"]

    def virtual_sink(self, suffix):
        name = self.prefix + "_" + suffix
        if not NAME.fullmatch(name):
            raise BridgeError("Invalid generated device name")
        module_arg = "sink_name=" + name
        result = self.command("load-module","module-null-sink",module_arg,
                              "format=s16ne","rate=16000","channels=1")
        if not result.strip().isdigit():
            raise BridgeError("Server returned invalid module ID")
        self.modules.append((int(result.strip()),module_arg))
        return name

    def index(self, kind, name):
        hits = [x for x in self.listing(kind) if x.get("name") == name]
        if len(hits)!=1:
            raise BridgeError(f"Virtual endpoint missing: {name}")
        return hits[0]["index"]

    def spawn(self, capture, device, suffix):
        name = self.prefix + "_" + suffix
        cmd = ["parec" if capture else "pacat", "--server="+self.server,
               "--device="+device, "--raw", "--format=s16ne", "--rate=16000",
               "--channels=1","--latency-msec=40","--process-time-msec=20",
               "--client-name=VoxBridge","--stream-name="+name,
               # PipeWire/WirePlumber must not move this private stream or fall
               # back to a different source/sink when the selected target vanishes.
               "--property=node.dont-reconnect=true",
               "--property=node.dont-fallback=true",
               "--property=node.dont-move=true"]
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL if capture else subprocess.PIPE,
                             stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                             stderr=None,bufsize=0,start_new_session=True,env=external_env())
        self.children.append(p)
        return p, name

    def validate_routes(self, expected, allow_missing=False):
        for kind, field, routes in expected:
            streams = self.listing(kind)
            for name, idx in routes.items():
                role=name.removeprefix(self.prefix+"_")
                hits = [s for s in streams if s.get("properties",{}).get("media.name")==name]
                if not hits and allow_missing:
                    return False
                if not hits:
                    self._route_miss(role,
                                     f"disappeared (expected {field} #{idx}); stopped. Reconnect/select the device and restart.")
                    continue
                if len(hits)!=1:
                    raise BridgeError(f"Audio route {role} is ambiguous; stopped.")
                actual=hits[0].get(field)
                # pactl versions can represent indices as JSON numbers or strings.
                if str(actual)!=str(idx):
                    self._route_miss(role,
                                     f"moved from {field} #{idx} to #{actual}; stopped. Select the intended device and restart.")
                    continue
                self.misses.pop(role, None)
        return True

    def _route_miss(self, role, detail):
        """Call apps can reconfigure audio for a moment; give node churn a
        bounded grace before failing closed, and announce it once on stderr."""
        now=time.monotonic()
        first=self.misses.get(role)
        if first is None:
            self.misses[role]=now
            print(f"VoxBridge: Audio route {role} {detail.split(';')[0]}; retrying for {int(self.GRACE_S)} s.",
                  file=sys.stderr)
            return
        if now-first>=self.GRACE_S:
            raise BridgeError("Audio route "+role+" "+detail)

    def module_rows(self):
        """(index, name, argument) triples. PipeWire-pulse's module JSON carries
        no index at all, so the short listing is the only source of indices."""
        rows=[]
        for line in self.command("list","short","modules").splitlines():
            cols=line.split("\t")
            if len(cols)>=3:
                rows.append((cols[0].strip(),cols[1].strip(),cols[2].strip()))
        return rows

    @staticmethod
    def _arg_sink_name(arg):
        try:
            tokens=shlex.split(str(arg))
        except ValueError:
            return None
        names=[t.split("=",1)[1] for t in tokens if t.startswith("sink_name=")]
        return names[0] if len(names)==1 else None

    def close(self):
        errors = []
        # Stop streaming before removing only our own virtual modules.
        for p in reversed(self.children):
            try:
                if p.poll() is None: p.terminate()
            except OSError as exc: errors.append(str(exc))
        for p in self.children:
            try: p.wait(timeout=1)
            except subprocess.TimeoutExpired:
                p.kill(); p.wait(timeout=2)
            finally:
                for f in (p.stdin,p.stdout):
                    if f: f.close()
        for idx,arg in reversed(self.modules):
            try:
                want=self._arg_sink_name(arg)
                rows=[r for r in self.module_rows() if r[1]=="module-null-sink" and r[0]==str(idx)]
                if not rows:
                    continue # the audio server already removed it
                if len(rows)>1:
                    errors.append(f"Module {idx} is ambiguous; left untouched")
                    continue
                row_arg=self._arg_sink_name(rows[0][2])
                if row_arg:
                    if row_arg==want:
                        self.command("unload-module",rows[0][0])
                    else:
                        errors.append(f"Module {idx} no longer matches ownership; left untouched")
                else:
                    # Some PipeWire versions return empty/normalized module argument text.
                    # Only accept a unique exact sink whose owner_module is the returned ID.
                    matches=[s for s in self.listing("sinks") if s.get("name")==want and str(s.get("owner_module"))==str(idx)]
                    if len(matches)==1:
                        self.command("unload-module",rows[0][0])
                    else:
                        errors.append(f"Module {idx} no longer matches ownership; left untouched")
            except (BridgeError, OSError, subprocess.SubprocessError, ValueError) as exc:
                errors.append(str(exc))
        self.modules.clear(); self.children.clear()
        if errors: print("Cleanup warning:", "; ".join(errors),file=sys.stderr)

class Framer:
    def __init__(self): self.pending = bytearray()
    def feed(self,data):
        if len(data)>MAX_PENDING:
            raise BridgeError("Capture buffer too large")
        self.pending.extend(data)
        while len(self.pending)>=FRAME_BYTES:
            frame=bytes(self.pending[:FRAME_BYTES]); del self.pending[:FRAME_BYTES]
            yield frame

def pump(pulse,core,inputs,outputs,expected,stopping,processor=None,echo=None):
    frames = [Framer(),Framer()]
    from voxbridge.playback import PlaybackQueue
    limits=[MAX_PENDING if processor is None or processor.routes[ch].mode in ("original","captions") else 16000*2*25 for ch in (0,1)]
    pending=[PlaybackQueue(limit,0.3 if limit==MAX_PENDING else 4) for limit in limits]
    with selectors.DefaultSelector() as sel:
        for ch,p in enumerate(inputs):
            if p is None:continue
            os.set_blocking(p.stdout.fileno(),False)
            sel.register(p.stdout,selectors.EVENT_READ,("read",ch))
        for p in outputs:
            if p is not None:os.set_blocking(p.stdin.fileno(),False)
        last_check=0.0
        while not stopping():
            if any(p.poll() is not None for p in pulse.children):
                raise BridgeError("Audio subprocess terminated")
            for buffer in pending:buffer.check()
            now=time.monotonic()
            if now-last_check>=0.5:
                pulse.validate_routes(expected)
                last_check=now
            if processor is not None:
                for ch,audio in processor.drain():
                    if outputs[ch] is None:raise BridgeError("Unexpected output on the disabled route")
                    if len(pending[ch])+len(audio)>16000*2*25:
                        raise BridgeError("Synthesized playback backlog; stopping")
                    pending[ch].extend(audio)
                    try:sel.register(outputs[ch].stdin,selectors.EVENT_WRITE,("write",ch))
                    except KeyError:pass
            for key,_ in sel.select(0.05):
                kind,ch=key.data
                if kind=="read":
                    try: data=os.read(key.fd,FRAME_BYTES*4)
                    except BlockingIOError: continue
                    if not data: raise BridgeError("Audio capture ended")
                    for frame in frames[ch].feed(data):
                        routed=core.route(ch,echo.capture(frame) if echo is not None and ch==0 else frame)
                        if processor is None:pending[ch].extend(routed)
                        else:pending[ch].extend(processor.accept(ch,routed))
                        limit=MAX_PENDING if processor is None or processor.routes[ch].mode in ("original","captions") else 16000*2*25
                        if len(pending[ch])>limit:
                            raise BridgeError("Playback stalled; stopping instead of replaying old audio")
                    if pending[ch]:
                        try: sel.register(outputs[ch].stdin,selectors.EVENT_WRITE,("write",ch))
                        except KeyError: pass
                else:
                    payload=pending[ch].peek(FRAME_BYTES*8)
                    try: count=os.write(key.fd,payload)
                    except BlockingIOError: continue
                    if count<=0: raise BridgeError("Audio playback ended")
                    if echo is not None and ch==1:echo.rendered(payload[:count])
                    pending[ch].consume(count)
                    if not pending[ch]: sel.unregister(key.fileobj)

def run(args):
    pulse=Pulse(local_server())
    if args.action=="devices":
        if args.json_devices:
            print(json.dumps(pulse.devices(),ensure_ascii=False));return
        for kind in ("sources","sinks"):
            print(kind.upper())
            for dev in pulse.listing(kind):
                print(" ",dev.get("name"))
        return
    listen=args.listen_only
    if not args.headphones or (not listen and not args.mic):
        raise BridgeError("Select required physical audio endpoints")
    if listen and (not args.config or args.mic or args.echo_delay_ms is not None or args.out_mode!="mute" or args.in_mode not in ("translate","captions","normalize")):
        raise BridgeError("Listening mode requires only a processed input route and no microphone or echo filter")
    if args.config:
        if not args.confirm_processed_audio:
            raise BridgeError("AI processing requires --confirm-processed-audio")
        if "captions" in (args.out_mode,args.in_mode) or "original" in (args.out_mode,args.in_mode):
            if not args.confirm_original_audio: raise BridgeError("Raw voice routes require --confirm-original-audio")
    elif not args.confirm_original_audio:
        raise BridgeError("Raw mode requires --confirm-original-audio")
    if not 100<=args.vad_silence_ms<=1000:
        raise BridgeError("VAD silence window must be 100–1000 ms")
    core=None
    processor=None
    echo=None
    stop=False
    def request_stop(*_):
        nonlocal stop
        stop=True
    old={sig:signal.signal(sig,request_stop) for sig in (signal.SIGINT,signal.SIGTERM)}
    try:
        mic=None if listen else pulse.device("sources",args.mic)
        headphones=pulse.device("sinks",args.headphones)
        core=Core(args.library)
        if args.config:
            from voxbridge.live import LiveProcessor
            from voxbridge.pipeline import Route
            routes=(Route(args.my_language,args.their_language,args.out_mode),
                    Route(args.their_language,args.my_language,args.in_mode))
            processor=LiveProcessor(args.config,args.allow_cloud,routes,args.vad_threshold,args.show_captions,args.json_events,silence_ms=args.vad_silence_ms,stream_captions=args.stream_captions)
        if args.echo_delay_ms is not None:
            from voxbridge.echo import AcousticFilter
            echo=AcousticFilter(args.echo_delay_ms)
        if stop:return
        # Device IDs can change while heavyweight models initialize. Resolve
        # the same explicit hardware name again before opening any stream.
        mic=None if listen else pulse.device("sources",args.mic)
        headphones=pulse.device("sinks",args.headphones)
        outgoing=None if listen else pulse.virtual_sink("microphone")
        incoming=pulse.virtual_sink("call_audio")
        out_idx=None if listen else pulse.index("sinks",outgoing)
        in_idx=pulse.index("sources",incoming+".monitor")
        if stop: return
        a,an=(None,None) if listen else pulse.spawn(True,args.mic,"capture_mic")
        b,bn=pulse.spawn(True,incoming+".monitor","capture_remote")
        c,cn=(None,None) if listen else pulse.spawn(False,outgoing,"send_to_call")
        d,dn=pulse.spawn(False,args.headphones,"listen_remote")
        capture_routes={bn:in_idx}
        playback_routes={dn:headphones}
        if not listen:
            capture_routes[an]=mic
            playback_routes[cn]=out_idx
        expected=[("source-outputs","source",capture_routes),("sink-inputs","sink",playback_routes)]
        deadline=time.monotonic()+3
        while not pulse.validate_routes(expected,allow_missing=True):
            if stop:return
            if time.monotonic()>deadline or any(p.poll() is not None for p in pulse.children):
                raise BridgeError("Could not verify audio stream routes")
            time.sleep(.05)
        if stop:return
        print("ACTIVE — "+("phrase interpretation" if processor else "original audio")+", no app recording. Ctrl+C to stop.",flush=True)
        if args.json_events:
            print("VB_EVENT "+json.dumps({"type":"call_routes","microphone":None if listen else outgoing+".monitor",
                                         "speaker":incoming,"listen_only":listen}),flush=True)
        if not listen:print(f"Call microphone: {outgoing}.monitor",flush=True)
        print(f"Call speaker: {incoming}",flush=True)
        pump(pulse,core,[a,b],[c,d],expected,lambda:stop,processor,echo)
    finally:
        try:
            try:
                pulse.close()
            finally:
                try:
                    if core: core.close()
                finally:
                    if processor: processor.close()
                    if echo: echo.close()
        finally:
            for sig,handler in old.items():signal.signal(sig,handler)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("devices","start"))
    parser.add_argument("--json-devices",action="store_true")
    parser.add_argument("--listen-only",action="store_true")
    parser.add_argument("--mic")
    parser.add_argument("--headphones")
    parser.add_argument("--confirm-original-audio",action="store_true")
    parser.add_argument("--confirm-processed-audio",action="store_true")
    parser.add_argument("--config",type=Path)
    parser.add_argument("--allow-cloud",action="store_true")
    parser.add_argument("--my-language",choices=("es","en"),default="es")
    parser.add_argument("--their-language",choices=("es","en"),default="en")
    parser.add_argument("--out-mode",choices=("original","captions","translate","normalize","mute"),default="translate")
    parser.add_argument("--in-mode",choices=("original","captions","translate","normalize","mute"),default="translate")
    parser.add_argument("--echo-delay-ms",type=int,help="Enable local SpeexDSP AEC with calibrated render delay")
    parser.add_argument("--vad-threshold",type=int,default=350)
    parser.add_argument("--vad-silence-ms",type=int,default=400,
                        help="Trailing silence that closes a phrase (100-1000 ms); shorter is snappier but splits intra-phrase pauses")
    parser.add_argument("--stream-captions",action="store_true",
                        help="Emit live partial transcripts while a phrase is still being spoken (best effort)")
    parser.add_argument("--show-captions",action="store_true")
    parser.add_argument("--json-events",action="store_true")
    parser.add_argument("--library",type=Path,default=resources()/"build/libvox_audio.so")
    try:
        run(parser.parse_args())
        return 0
    except (RuntimeError,OSError,ValueError,subprocess.SubprocessError) as exc:
        print("VoxBridge:",exc,file=sys.stderr)
        return 1

if __name__=="__main__":
    sys.exit(main())
