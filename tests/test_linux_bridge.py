import importlib.util
import os
from pathlib import Path
import struct
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("bridge",ROOT/"adapters/linux/bridge.py")
bridge=importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)

class FakePulse(bridge.Pulse):
    def __init__(self):
        self.prefix="voxbridge_test"
        self.modules=[]
        self.children=[]
        self.data={}
        self.calls=[]
    def listing(self,kind): return self.data.get(kind,[])
    def command(self,*args):
        self.calls.append(args)
        return "12\n" if args[0]=="load-module" else ""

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
    def test_route_validation(self):
        p=FakePulse()
        expected=[("source-outputs","source",{"capture":4})]
        self.assertFalse(p.validate_routes(expected,allow_missing=True))
        p.data["source-outputs"]=[{"source":4,"properties":{"media.name":"capture"}}]
        self.assertTrue(p.validate_routes(expected))
        p.data["source-outputs"][0]["source"]=5
        with self.assertRaises(bridge.BridgeError): p.validate_routes(expected)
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
    def test_no_remote_server_fallback(self):
        with patch.dict(os.environ,{"PULSE_SERVER":"tcp:example.com"}):
            with patch.object(Path,"stat",side_effect=FileNotFoundError):
                with self.assertRaises(bridge.BridgeError):bridge.local_server()

if __name__=="__main__":unittest.main()
