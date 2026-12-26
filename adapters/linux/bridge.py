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
# A killed stream (e.g. a Bluetooth profile switch destroying its endpoint
# node) is re-spawned against the same explicit device, bounded per session.
MAX_RESPAWNS = 3
RECONNECT_GRACE_S = 5.0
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

    def virtual_source(self, suffix, master):
        # PipeWire silently refuses a sink monitor as the system default source,
        # so the virtual microphone is a remap source fed by the null sink's
        # monitor: a real source that meeting apps capture from and that can
        # become the system default microphone.
        name = self.prefix + "_" + suffix
        if not NAME.fullmatch(name):
            raise BridgeError("Invalid generated device name")
        # PipeWire node names are global: a source sharing a name with any
        # sink makes set-default-source fail with "no such entity".
        if any(x.get("name") == name for x in self.listing("sinks") + self.listing("sources")):
            raise BridgeError("Virtual endpoint name collides with an existing device")
        module_arg = "master=" + master + ".monitor source_name=" + name
        result = self.command("load-module","module-remap-source",
                              "master=" + master + ".monitor","source_name=" + name,
                              "channels=1","channel_map=mono")
        if not result.strip().isdigit():
            raise BridgeError("Server returned invalid module ID")
        self.modules.append((int(result.strip()),module_arg))
        # The fresh node takes a moment to become resolvable; fail early here
        # instead of letting the default-microphone toggle hit "no such entity".
        deadline = time.monotonic() + 3
        while True:
            try:
                self.index("sources", name)
                return name
            except BridgeError:
                if time.monotonic() > deadline:
                    raise BridgeError(f"Virtual endpoint missing: {name}")
                time.sleep(.05)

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
    def _arg_device_name(arg):
        try:
            tokens=shlex.split(str(arg))
        except ValueError:
            return None
        names=[t.split("=",1)[1] for t in tokens
               if t.startswith(("sink_name=","source_name="))]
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
                want=self._arg_device_name(arg)
                rows=[r for r in self.module_rows()
                      if r[1] in ("module-null-sink","module-remap-source") and r[0]==str(idx)]
                if not rows:
                    continue # the audio server already removed it
                if len(rows)>1:
                    errors.append(f"Module {idx} is ambiguous; left untouched")
                    continue
                row_arg=self._arg_device_name(rows[0][2])
                if row_arg:
                    if row_arg==want:
                        self.command("unload-module",rows[0][0])
                    else:
                        errors.append(f"Module {idx} no longer matches ownership; left untouched")
                else:
                    # Some PipeWire versions return empty/normalized module argument text.
                    # Only accept a unique exact device whose owner_module is the returned ID.
                    matches=[s for kind in ("sinks","sources") for s in self.listing(kind)
                             if s.get("name")==want and str(s.get("owner_module"))==str(idx)]
                    if len(matches)==1:
                        self.command("unload-module",rows[0][0])
                    else:
                        errors.append(f"Module {idx} no longer matches ownership; left untouched")
            except (BridgeError, OSError, subprocess.SubprocessError, ValueError) as exc:
                errors.append(str(exc))
        self.modules.clear(); self.children.clear()
        if errors: print("Cleanup warning:", "; ".join(errors),file=sys.stderr)

class Stream:
    """One parec/pacat child that knows how to find its endpoint again.

    Bluetooth headsets switch profiles (A2DP <-> HFP) when a call app or our
    own microphone stream opens; the server then destroys and rebuilds the
    endpoint node and kills the streams attached to the old node. The device
    *name* stays stable, so a killed stream can be re-spawned against the
    same explicit device and re-validated against the new node index. Privacy
    invariants are unchanged: the child is always pinned to the device the
    user selected, never to a fallback.
    """
    def __init__(self, pulse, role, capture, device, slot):
        self.pulse=pulse;self.role=role;self.capture=capture
        self.device=device;self.slot=slot
        self.name=pulse.prefix+"_"+role
        self.deaths=0;self.waiting=False;self.waiting_since=0.0;self.last_try=0.0
        self.proc=None
        self.spawn()
    def spawn(self):
        self.proc,_=self.pulse.spawn(self.capture,self.device,self.role)
        return self.proc
    def node_index(self):
        resolve=self.pulse.index if self.device.startswith("voxbridge_") else self.pulse.device
        return resolve("sources" if self.capture else "sinks",self.device)

class Framer:
    def __init__(self): self.pending = bytearray()
    def feed(self,data):
        if len(data)>MAX_PENDING:
            raise BridgeError("Capture buffer too large")
        self.pending.extend(data)
        while len(self.pending)>=FRAME_BYTES:
            frame=bytes(self.pending[:FRAME_BYTES]); del self.pending[:FRAME_BYTES]
            yield frame

def pump(pulse,core,streams,expected,stopping,processor=None,echo=None):
    from voxbridge.microphone import MicrophoneControl
    microphone=MicrophoneControl()
    frames = [Framer(),Framer()]
    from voxbridge.playback import PlaybackQueue
    limits=[MAX_PENDING if processor is None or processor.routes[ch].mode in ("original","captions") else 16000*2*25 for ch in (0,1)]
    pending=[PlaybackQueue(limit,0.3 if limit==MAX_PENDING else 4) for limit in limits]
    inputs=[None,None];outputs=[None,None]
    cap_by_slot={st.slot:st for st in streams if st.capture}
    out_by_slot={st.slot:st for st in streams if not st.capture}
    for st in streams:(inputs if st.capture else outputs)[st.slot]=st.proc
    with selectors.DefaultSelector() as sel:
        def attach_write(ch):
            # Never touch a dead pipe: a stream awaiting reconnect keeps its
            # backlog buffered and re-registers when its new child spawns.
            # Empty pending must never register: writing b"" returns 0 and
            # would be misread as "playback ended".
            st=out_by_slot.get(ch)
            if st is None or st.waiting or outputs[ch] is None or not pending[ch]:return
            try:sel.register(outputs[ch].stdin,selectors.EVENT_WRITE,("write",ch))
            except KeyError:pass
        def detach_write(ch):
            if outputs[ch] is None:return
            try:sel.unregister(outputs[ch].stdin)
            except (KeyError,ValueError):pass
        for st in streams:
            if st.capture:
                os.set_blocking(st.proc.stdout.fileno(),False)
                sel.register(st.proc.stdout,selectors.EVENT_READ,("read",st.slot))
            else:
                os.set_blocking(st.proc.stdin.fileno(),False)
        def detach(st):
            try:sel.unregister(st.proc.stdout if st.capture else st.proc.stdin)
            except (KeyError,ValueError):pass
            for f in (st.proc.stdout,st.proc.stdin):
                if f is not None:
                    try:f.close()
                    except OSError:pass
        def handle_death(st,now):
            if st.deaths>=MAX_RESPAWNS:
                raise BridgeError(f"Audio stream {st.role} died {st.deaths+1} times on {st.device}; stopped. A Bluetooth headset switching profiles can kill streams; use a wired headset or separate microphone and speaker.")
            print(f"VoxBridge: Audio stream {st.role} terminated; reconnecting to {st.device} ({st.deaths+1}/{MAX_RESPAWNS}).",file=sys.stderr)
            st.deaths+=1;st.waiting=True;st.waiting_since=now;st.last_try=0.0
            detach(st)
            expected[0 if st.capture else 1][2].pop(st.name,None)
            st.proc=None
        def revive(st,now):
            idx=st.node_index()
            st.spawn()
            (inputs if st.capture else outputs)[st.slot]=st.proc
            expected[0 if st.capture else 1][2][st.name]=idx
            st.waiting=False
            if st.capture:
                frames[st.slot]=Framer() # never splice pre-gap audio into a new frame
                os.set_blocking(st.proc.stdout.fileno(),False)
                sel.register(st.proc.stdout,selectors.EVENT_READ,("read",st.slot))
            else:
                os.set_blocking(st.proc.stdin.fileno(),False)
                attach_write(st.slot)
        def clear_microphone():
            pending[0].clear()
            frames[0]=Framer()
            capture=inputs[0]
            if capture is not None and not capture.stdout.closed:
                # Do not revive audio captured while muted on the next read.
                for _ in range(32):
                    try:
                        if not os.read(capture.stdout.fileno(),FRAME_BYTES*8):break
                    except BlockingIOError:break
            # Flush PCM already handed to pacat, not just the Python queue.
            st=out_by_slot.get(0)
            if st is not None and st.proc is not None:
                proc=st.proc
                detach(st)
                proc.terminate()
                try:proc.wait(timeout=1)
                except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=1)
                revive(st,time.monotonic())
        last_check=0.0
        while not stopping():
            microphone.apply(processor,clear_microphone)
            now=time.monotonic()
            for st in streams:
                if st.proc is not None and st.proc.poll() is not None:
                    handle_death(st,now)
                elif st.waiting:
                    if now-st.waiting_since>RECONNECT_GRACE_S:
                        raise BridgeError(f"Audio stream {st.role} could not reconnect to {st.device}; stopped.")
                    if now-st.last_try<0.25:continue
                    st.last_try=now
                    try:revive(st,now)
                    except BridgeError:pass # endpoint not rebuilt yet; keep waiting
            for ch,buffer in enumerate(pending):
                buffer.check()
                if not buffer:detach_write(ch)
            if now-last_check>=0.5:
                pulse.validate_routes(expected)
                last_check=now
            if processor is not None:
                for item in processor.drain():
                    ch,audio=item
                    if outputs[ch] is None:raise BridgeError("Unexpected output on the disabled route")
                    pending[ch].extend(audio,phrase=getattr(item,"phrase",None))
                    attach_write(ch)
            for key,_ in sel.select(0.05):
                kind,ch=key.data
                if kind=="read":
                    try: data=os.read(key.fd,FRAME_BYTES*4)
                    except BlockingIOError: continue
                    if not data:
                        st=cap_by_slot.get(ch)
                        if st is None or st.proc is None:continue
                        if st.proc.poll() is not None:handle_death(st,time.monotonic());continue
                        raise BridgeError("Audio capture ended")
                    if ch==0 and microphone.muted:
                        continue
                    for frame in frames[ch].feed(data):
                        routed=core.route(ch,echo.capture(frame) if echo is not None and ch==0 else frame)
                        if processor is None:pending[ch].extend(routed)
                        else:pending[ch].extend(processor.accept(ch,routed))
                    attach_write(ch) if pending[ch] else detach_write(ch)
                else:
                    payload=pending[ch].peek(FRAME_BYTES*8)
                    if not payload:
                        detach_write(ch)
                        continue
                    try: count=os.write(key.fd,payload)
                    except BlockingIOError: continue
                    except BrokenPipeError: continue # reader died; the death check reconnects it
                    if count<=0:
                        st=out_by_slot.get(ch)
                        if st is None or st.proc is None:continue
                        if st.proc.poll() is not None:handle_death(st,time.monotonic());continue
                        raise BridgeError("Audio playback ended")
                    if echo is not None and ch==1:echo.rendered(payload[:count])
                    pending[ch].consume(count)
                    if not pending[ch]: detach_write(ch)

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
    if not 160<=args.max_segment_ms<=8000:
        raise BridgeError("Max segment length must be 160–8000 ms")
    core=None
    processor=None
    echo=None
    stop=False
    def request_stop(*_):
        nonlocal stop
        stop=True
    old={sig:signal.signal(sig,request_stop) for sig in (signal.SIGINT,signal.SIGTERM)}
    try:
        # Fail fast on a bad endpoint name before loading heavyweight models.
        if not listen:pulse.device("sources",args.mic)
        pulse.device("sinks",args.headphones)
        core=Core(args.library)
        if args.config:
            from voxbridge.live import LiveProcessor
            from voxbridge.pipeline import Route
            routes=(Route(args.my_language,args.their_language,args.out_mode),
                    Route(args.their_language,args.my_language,args.in_mode,theirs=True))
            processor=LiveProcessor(args.config,args.allow_cloud,routes,args.vad_threshold,args.show_captions,args.json_events,silence_ms=args.vad_silence_ms,stream_captions=args.stream_captions,max_segment_ms=args.max_segment_ms)
        if args.echo_delay_ms is not None:
            from voxbridge.echo import AcousticFilter
            echo=AcousticFilter(args.echo_delay_ms)
        if stop:return
        # Stream construction resolves the same explicit hardware names again
        # (device IDs can change while heavyweight models initialize) and pins
        # each child to them before opening any stream.
        outgoing=None if listen else pulse.virtual_sink("mic_sink")
        mic=None if listen else pulse.virtual_source("microphone",outgoing)
        incoming=pulse.virtual_sink("call_audio")
        if stop: return
        streams=[]
        if not listen:streams.append(Stream(pulse,"capture_mic",True,args.mic,0))
        streams.append(Stream(pulse,"capture_remote",True,incoming+".monitor",1))
        if not listen:streams.append(Stream(pulse,"send_to_call",False,outgoing,0))
        streams.append(Stream(pulse,"listen_remote",False,args.headphones,1))
        capture_routes={st.name:st.node_index() for st in streams if st.capture}
        playback_routes={st.name:st.node_index() for st in streams if not st.capture}
        expected=[("source-outputs","source",capture_routes),("sink-inputs","sink",playback_routes)]
        deadline=time.monotonic()+3
        while not pulse.validate_routes(expected,allow_missing=True):
            if stop:return
            dead=next((st for st in streams if st.proc.poll() is not None),None)
            if dead is not None:
                raise BridgeError(f"Audio stream {dead.role} terminated while starting; stopped.")
            if time.monotonic()>deadline:
                raise BridgeError("Could not verify audio stream routes")
            time.sleep(.05)
        if stop:return
        print("ACTIVE — "+("phrase interpretation" if processor else "original audio")+", no app recording. Ctrl+C to stop.",flush=True)
        if args.json_events:
            print("VB_EVENT "+json.dumps({"type":"call_routes","microphone":None if listen else mic,
                                         "speaker":incoming,"listen_only":listen}),flush=True)
        if not listen:print(f"Call microphone: {mic}",flush=True)
        print(f"Call speaker: {incoming}",flush=True)
        pump(pulse,core,streams,expected,lambda:stop,processor,echo)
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
    parser.add_argument("--max-segment-ms",type=int,default=4000,
                        help="Maximum phrase length before a forced cut (160-8000 ms); bounds worst-case latency")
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
