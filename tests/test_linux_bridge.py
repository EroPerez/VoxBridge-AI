import argparse
import importlib.util
import io
import os
from pathlib import Path
import struct
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("bridge",ROOT/"adapters/linux/bridge.py")
bridge=importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)

class FakePulse(bridge.Pulse):
    def __init__(self):
        self.prefix="voxbridge_test"
        self.modules=[]
        self.children=[]
        self.misses={}
        self.data={}
        self.calls=[]
    def listing(self,kind): return self.data.get(kind,[])
    def index(self,kind,name): return 77
    def command(self,*args):
        self.calls.append(args)
        if args[0]=="load-module": return "12\n"
        if args[:3]==("list","short","modules"):
            # PipeWire-pulse module JSON has no index; the short listing does.
            return "".join(f"{m.get('index','')}\t{m.get('name','')}\t{m.get('argument','')}\n"
                           for m in self.data.get("modules",[]))
        return ""

class FakeAudioProc:
    """Real pipes plus a poll() switch, so pump can be driven without spawning."""
    def __init__(self,capture,rc=None):
        self.rc=rc
        r,w=os.pipe()
        if capture:
            self.stdout=os.fdopen(r,"rb",buffering=0);self.stdin=None;self.peer=w
        else:
            self.stdin=os.fdopen(w,"wb",buffering=0);self.stdout=None;self.peer=r
    def poll(self): return self.rc
    def close(self):
        for f in (self.stdout,self.stdin):
            if f is not None:
                try:f.close()
                except OSError:pass
        try: os.close(self.peer)
        except OSError: pass

class RevivePulse:
    """Fake audio server whose node indices and spawn behaviour are scripted."""
    def __init__(self,node=77,node_error=None,die_on_spawn=False):
        self.prefix="voxbridge_t";self.spawned=[]
        self.node=node;self.node_error=node_error;self.die_on_spawn=die_on_spawn
    def spawn(self,capture,device,suffix):
        rc=1 if self.die_on_spawn else None
        p=FakeAudioProc(capture,rc=rc)
        self.spawned.append(p)
        return p,self.prefix+"_"+suffix
    def device(self,kind,name):
        if self.node_error: raise self.node_error
        return self.node
    index=device
    def validate_routes(self,expected,allow_missing=False): return True

class LinuxBridgeTests(unittest.TestCase):
    def test_native_duplex(self):
        c=bridge.Core(ROOT/"build/libvox_audio.so")
        try:
            a=struct.pack("=320h", *([1234]*320))
            b=struct.pack("=320h", *([-4321]*320))
            self.assertEqual(c.route(0,a),a)
            self.assertEqual(c.route(1,b),b)
            with self.assertRaises(bridge.BridgeError): c.route(0,b[:-1])
            with self.assertRaises(bridge.BridgeError): c.route(2,b)
        finally: c.close()
    def test_fragment_reassembly(self):
        frame=bytes(range(256))*2+bytes(range(128))
        f=bridge.Framer()
        self.assertEqual(list(f.feed(frame[:13])),[])
        self.assertEqual(list(f.feed(frame[13:]+frame)),[frame,frame])
        self.assertEqual(f.pending,b"")
    def test_capture_limit(self):
        with self.assertRaises(bridge.BridgeError):
            list(bridge.Framer().feed(b"x"*(bridge.MAX_PENDING+1)))
    def test_select_exact_device(self):
        p=FakePulse()
        p.data["sources"]=[{"name":"alsa_input.test","index":4},
                           {"name":"some.monitor","index":5},
                           {"name":"misleading","monitor_of_sink":8,"index":6}]
        self.assertEqual(p.device("sources","alsa_input.test"),4)
        for bad in ["@DEFAULT_SOURCE@","some.monitor","misleading","missing","voxbridge_test"]:
            with self.subTest(bad=bad), self.assertRaises(bridge.BridgeError):
                p.device("sources",bad)
    def test_bluetooth_device_with_colon_address(self):
        p=FakePulse()
        # Generic BlueZ address; the exact server match is still mandatory.
        name="bluez_input.00:11:22:33:44:55"
        p.data["sources"]=[{"name":name,"index":42}]
        self.assertEqual(p.device("sources",name),42)
        for bad in (name+".monitor",name+";other","--server:remote","voxbridge_"+name):
            with self.subTest(bad=bad), self.assertRaises(bridge.BridgeError):
                p.device("sources",bad)
    def test_device_picker_filters_monitors_and_reports_bluetooth(self):
        p=FakePulse()
        bt="bluez_input.00:11:22:33:44:55"
        p.data["sources"]=[{"name":bt,"description":"Headset microphone","state":"SUSPENDED","mute":True},
                           {"name":"old.monitor"},{"name":"voxbridge_orphan_microphone.monitor"},
                           {"name":"hidden","monitor_of_sink":99}]
        p.data["sinks"]=[{"name":"alsa_output.test","description":"Speakers","state":"RUNNING"}]
        with patch.object(p,"command",side_effect=[bt,"alsa_output.test"]):
            result=p.devices()
        self.assertEqual(len(result["sources"]),1)
        self.assertEqual(result["sources"][0],{"id":bt,"name":"Headset microphone",
            "default":True,"state":"SUSPENDED","muted":True,"kind":"bluetooth"})
        self.assertTrue(result["sinks"][0]["default"])

    def test_device_listing_replaces_placeholder_descriptions(self):
        p=FakePulse()
        # pactl JSON reports unset descriptions as the literal "(null)" string.
        p.data["sources"]=[{"name":"alsa_input.test","description":"(null)",
                            "properties":{"device.description":"Ryzen HD Audio Controller"},
                            "state":"SUSPENDED","mute":False}]
        p.data["sinks"]=[{"name":"alsa_output.test","description":"N/A"}]
        with patch.object(p,"command",side_effect=["alsa_input.test","alsa_output.test"]):
            result=p.devices()
        self.assertEqual(result["sources"][0]["name"],"Ryzen HD Audio Controller")
        self.assertEqual(result["sinks"][0]["name"],"alsa_output.test")

    def test_listen_only_opens_no_microphone_or_outgoing_sink(self):
        pulse=Mock()
        pulse.prefix="voxbridge_session"
        pulse.device.return_value=12
        pulse.virtual_sink.return_value="voxbridge_session_call_audio"
        pulse.index.return_value=14
        pulse.spawn.side_effect=[(Mock(),"capture"),(Mock(),"playback")]
        pulse.validate_routes.return_value=True
        args=argparse.Namespace(action="start",listen_only=True,mic=None,headphones="physical",
            config=ROOT/"configs/installed.example.json",confirm_processed_audio=True,
            confirm_original_audio=False,out_mode="mute",in_mode="translate",my_language="es",
            their_language="en",echo_delay_ms=None,allow_cloud=False,vad_threshold=350,
            vad_silence_ms=400,stream_captions=False,max_segment_ms=4000,
            show_captions=True,json_events=False,library=ROOT/"build/libvox_audio.so")
        with patch.object(bridge,"Pulse",return_value=pulse),patch.object(bridge,"local_server"), \
             patch.object(bridge,"Core"),patch("voxbridge.live.LiveProcessor"),patch.object(bridge,"pump") as pump:
            bridge.run(args)
        self.assertEqual([call.args for call in pulse.device.call_args_list],[("sinks","physical")]*2)
        pulse.virtual_sink.assert_called_once_with("call_audio")
        self.assertEqual(pulse.spawn.call_args_list[0].args,(True,"voxbridge_session_call_audio.monitor","capture_remote"))
        self.assertEqual(pulse.spawn.call_args_list[1].args,(False,"physical","listen_remote"))
        streams=pump.call_args.args[2]
        self.assertEqual([st.role for st in streams],["capture_remote","listen_remote"])
        expected=pump.call_args.args[3]
        self.assertEqual(list(expected[0][2]),["voxbridge_session_capture_remote"])
        self.assertEqual(list(expected[1][2]),["voxbridge_session_listen_remote"])
        pulse.close.assert_called_once()

    def test_call_mode_writes_into_null_sink_and_exposes_remap_source(self):
        # PipeWire refuses a sink monitor as the default source, so the virtual
        # microphone is a remap source fed by the null sink; the bridge writes
        # the interpreted speech into the sink and apps capture the source.
        pulse=Mock()
        pulse.prefix="voxbridge_session"
        pulse.device.return_value=12
        pulse.virtual_sink.side_effect=["voxbridge_session_mic_sink","voxbridge_session_call_audio"]
        pulse.virtual_source.return_value="voxbridge_session_microphone"
        pulse.index.return_value=14
        pulse.spawn.side_effect=[(Mock(),"capture_mic"),(Mock(),"capture_remote"),
                                 (Mock(),"send_to_call"),(Mock(),"listen_remote")]
        pulse.validate_routes.return_value=True
        args=argparse.Namespace(action="start",listen_only=False,mic="alsa_input.test",headphones="physical",
            config=ROOT/"configs/installed.example.json",confirm_processed_audio=True,
            confirm_original_audio=False,out_mode="translate",in_mode="translate",my_language="es",
            their_language="en",echo_delay_ms=None,allow_cloud=False,vad_threshold=350,
            vad_silence_ms=400,stream_captions=False,max_segment_ms=4000,
            show_captions=True,json_events=True,library=ROOT/"build/libvox_audio.so")
        with patch.object(bridge,"Pulse",return_value=pulse),patch.object(bridge,"local_server"), \
             patch.object(bridge,"Core"),patch("voxbridge.live.LiveProcessor"), \
             patch.object(bridge,"pump") as pump,patch("sys.stdout",new_callable=io.StringIO) as out:
            bridge.run(args)
        self.assertEqual([call.args for call in pulse.virtual_sink.call_args_list],
                         [("mic_sink",),("call_audio",)])
        pulse.virtual_source.assert_called_once_with("microphone","voxbridge_session_mic_sink")
        self.assertEqual([call.args for call in pulse.spawn.call_args_list],
                         [(True,"alsa_input.test","capture_mic"),
                          (True,"voxbridge_session_call_audio.monitor","capture_remote"),
                          (False,"voxbridge_session_mic_sink","send_to_call"),
                          (False,"physical","listen_remote")])
        line=next(line for line in out.getvalue().splitlines() if line.startswith("VB_EVENT "))
        self.assertIn('"microphone": "voxbridge_session_microphone"',line)
        self.assertNotIn(".monitor",line.split('"speaker"')[0])
        expected=pump.call_args.args[3]
        self.assertEqual(list(expected[0][2]),["voxbridge_session_capture_mic","voxbridge_session_capture_remote"])
        self.assertEqual(list(expected[1][2]),["voxbridge_session_send_to_call","voxbridge_session_listen_remote"])
        pulse.close.assert_called_once()

    def test_virtual_source_rejects_name_collision(self):
        # PipeWire node names are global; a source sharing a sink name makes
        # set-default-source fail with "no such entity" much later.
        p=FakePulse()
        p.data["sinks"]=[{"name":"voxbridge_test_microphone"}]
        with self.assertRaisesRegex(bridge.BridgeError,"collides"):
            p.virtual_source("microphone","voxbridge_test_call_audio")

    def test_cleanup_remap_source_module(self):
        p=FakePulse()
        n=p.virtual_source("microphone","voxbridge_test_call_audio")
        self.assertEqual(n,"voxbridge_test_microphone")
        self.assertIn(("load-module","module-remap-source","master=voxbridge_test_call_audio.monitor",
                       "source_name=voxbridge_test_microphone","channels=1","channel_map=mono"),p.calls)
        p.data["modules"]=[{"index":12,"name":"module-remap-source",
                            "argument":"source_name="+n+" master=voxbridge_test_call_audio.monitor"}]
        p.close()
        self.assertIn(("unload-module","12"),p.calls)
        q=FakePulse();q.virtual_source("microphone","voxbridge_test_call_audio")
        q.data["modules"]=[{"index":12,"name":"module-remap-source","argument":"source_name=unrelated"}]
        with patch("sys.stderr"): q.close()
        self.assertNotIn(("unload-module","12"),q.calls)

    def test_listen_only_pcm_pump_uses_remote_channel(self):
        # Real anonymous pipes and compiled core, synthetic PCM and a deterministic
        # processor. No physical input or output is opened by this test.
        input_read,input_write=os.pipe()
        output_read,output_write=os.pipe()
        core=bridge.Core(ROOT/"build/libvox_audio.so")
        source=os.fdopen(input_read,"rb",buffering=0)
        sink=os.fdopen(output_write,"wb",buffering=0)
        raw=struct.pack("<320h", *([1000]*320))
        synthesized=struct.pack("<320h", *([-2000]*320))
        seen=[]
        ready=[]
        from voxbridge.pipeline import Route
        class Processor:
            routes=(Route("es","en","mute"), Route("en","es","translate"))
            def accept(self,ch,frame):
                seen.append((ch,frame))
                ready.append((ch,synthesized))
                return b""
            def drain(self):
                while ready:yield ready.pop(0)
        received=bytearray()
        os.set_blocking(output_read,False)
        deadline=time.monotonic()+2
        def stopping():
            try:received.extend(os.read(output_read,640))
            except BlockingIOError:pass
            return len(received)>=640 or time.monotonic()>deadline
        class PlainStream:
            def __init__(self,capture,slot,proc):
                self.capture=capture;self.slot=slot;self.proc=proc
                self.name="voxbridge_test";self.deaths=0;self.waiting=False
                self.waiting_since=0.0;self.last_try=0.0
        streams=[PlainStream(True,1,SimpleNamespace(stdout=source,poll=lambda:None)),
                 PlainStream(False,1,SimpleNamespace(stdin=sink,poll=lambda:None))]
        try:
            os.write(input_write,raw)
            bridge.pump(SimpleNamespace(children=[],validate_routes=lambda *_:True),core,
                        streams,[],stopping,Processor())
            self.assertEqual(seen,[(1,raw)])
            self.assertEqual(bytes(received),synthesized)
        finally:
            core.close();source.close();sink.close()
            os.close(input_write);os.close(output_read)

    def test_pump_respawns_killed_stream_and_revalidates_route(self):
        # A killed stream (Bluetooth profile switch) is re-spawned against the
        # same explicit device and its route re-validated on the new node.
        fp=RevivePulse(node=88)
        cap=bridge.Stream(fp,"capture_mic",True,"phys_mic",0)
        play=bridge.Stream(fp,"listen_remote",False,"phys_head",1)
        expected=[("source-outputs","source",{cap.name:77}),("sink-inputs","sink",{play.name:77})]
        cap.proc.rc=1
        ticks={"n":0}
        def stopping():
            ticks["n"]+=1
            return ticks["n"]>12
        err=io.StringIO()
        try:
            with patch("sys.stderr",err):
                bridge.pump(fp,None,[cap,play],expected,stopping)
            self.assertEqual(len(fp.spawned),3)  # two initial children + one respawn
            self.assertEqual(expected[0][2][cap.name],88)  # route re-validated on the new node
            self.assertFalse(cap.waiting)
            self.assertIn("reconnecting to phys_mic",err.getvalue())
        finally:
            for p in fp.spawned: p.close()

    def test_pump_reconnect_grace_then_fails_closed(self):
        fp=RevivePulse(node_error=bridge.BridgeError("Unknown or ambiguous sources device: gone"))
        cap=bridge.Stream(fp,"capture_mic",True,"gone_mic",0)
        expected=[("source-outputs","source",{cap.name:77}),("sink-inputs","sink",{})]
        cap.proc.rc=1
        try:
            with patch("sys.stderr"), patch.object(bridge,"RECONNECT_GRACE_S",0.3):
                with self.assertRaisesRegex(bridge.BridgeError,"could not reconnect"):
                    bridge.pump(fp,None,[cap],expected,lambda:False)
        finally:
            for p in fp.spawned: p.close()

    def test_pump_gives_up_after_bounded_respawns(self):
        fp=RevivePulse(die_on_spawn=True)
        cap=bridge.Stream(fp,"capture_mic",True,"phys_mic",0)
        expected=[("source-outputs","source",{cap.name:77}),("sink-inputs","sink",{})]
        try:
            with patch("sys.stderr"), patch.object(bridge,"MAX_RESPAWNS",1):
                with self.assertRaisesRegex(bridge.BridgeError,"died 2 times"):
                    bridge.pump(fp,None,[cap],expected,lambda:False)
        finally:
            for p in fp.spawned: p.close()

    def test_route_validation(self):
        p=FakePulse()
        expected=[("source-outputs","source",{"capture":4})]
        self.assertFalse(p.validate_routes(expected,allow_missing=True))
        p.data["source-outputs"]=[{"source":4,"properties":{"media.name":"capture"}}]
        self.assertTrue(p.validate_routes(expected))
        p.data["source-outputs"][0]["source"]=5
        with patch("sys.stderr"):
            p.validate_routes(expected)  # first miss: warning on stderr, grace holds
            p.GRACE_S=0                  # grace exhausted → fail closed
            with self.assertRaisesRegex(bridge.BridgeError,"capture moved from source #4 to #5"):
                p.validate_routes(expected)
        p.data["source-outputs"][0]["source"]="4"
        self.assertTrue(p.validate_routes(expected))  # recovery clears the miss record
        p.data["source-outputs"]=[]
        with patch("sys.stderr"):
            p.validate_routes(expected)  # a fresh miss warns again instead of raising
            with self.assertRaisesRegex(bridge.BridgeError,"capture disappeared"):
                p.validate_routes(expected)
    def test_cleanup_only_owned_module(self):
        p=FakePulse()
        n=p.virtual_sink("microphone")
        self.assertEqual(n,"voxbridge_test_microphone")
        p.data["modules"]=[{"index":12,"name":"module-null-sink","argument":"sink_name="+n+" rate=16000"}]
        p.close()
        self.assertIn(("unload-module","12"),p.calls)
        q=FakePulse();q.virtual_sink("microphone")
        q.data["modules"]=[{"index":12,"name":"module-null-sink","argument":"sink_name=unrelated"}]
        with patch("sys.stderr"): q.close()
        self.assertNotIn(("unload-module","12"),q.calls)
    def test_cleanup_normalized_arguments_and_owner(self):
        for argument in ('sink_name="voxbridge_test_microphone"', ""):
            p=FakePulse()
            name=p.virtual_sink("microphone")
            p.data["modules"]=[{"index":"12","name":"module-null-sink","argument":argument}]
            p.data["sinks"]=[{"name":name,"owner_module":12}]
            p.close()
            self.assertIn(("unload-module","12"),p.calls)
        q=FakePulse();q.virtual_sink("microphone")
        q.data["modules"]=[{"index":12,"name":"module-null-sink","argument":"sink_name=other"}]
        q.data["sinks"]=[{"name":"voxbridge_test_microphone","owner_module":12}]
        with patch("sys.stderr"):q.close()
        self.assertNotIn(("unload-module","12"),q.calls)

    def test_spawn_disables_automatic_target_relocation(self):
        p=FakePulse();p.server="unix:/test"
        with patch.object(bridge.subprocess,"Popen") as start:
            p.spawn(False,"physical","listen_remote")
        cmd=start.call_args.args[0]
        self.assertIn("--device=physical",cmd)
        for flag in ("node.dont-reconnect","node.dont-fallback","node.dont-move"):
            self.assertIn("--property="+flag+"=true",cmd)

    def test_no_remote_server_fallback(self):
        with patch.dict(os.environ,{"PULSE_SERVER":"tcp:example.com"}):
            with patch.object(Path,"stat",side_effect=FileNotFoundError):
                with self.assertRaises(bridge.BridgeError):bridge.local_server()

if __name__=="__main__":unittest.main()
