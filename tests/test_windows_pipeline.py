import importlib.util
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from voxbridge.pipeline import Route
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("windows_bridge",ROOT/"adapters/windows/bridge.py")
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
class WindowsPipelineTests(TestCase):
    def test_processed_and_raw_route(self):
        class Audio:
            def __init__(self):self.inputs=[[b"a"*640],[b"b"*640]];self.outputs=[]
            def step(self):pass
            def take(self,ch):return self.inputs[ch].pop() if self.inputs[ch] else None
            def submit(self,ch,frame):self.outputs.append((ch,frame));return True
        class Processor:
            routes=(Route("es","en","translate"),Route("en","es","captions"))
            def accept(self,ch,frame):return frame if ch==1 else b""
            def drain(self):yield 0,b"z"*646
        a=Audio();checks=iter((False,True))
        with patch.object(module.time,"sleep"):module.loop(a,Processor(),lambda:next(checks))
        self.assertEqual(a.outputs,[(0,b"z"*640),(0,b"z"*6+bytes(634)),(1,b"b"*640)])
