import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock
from voxbridge.pipeline import Route, FRAME

spec=importlib.util.spec_from_file_location("mac_bridge", Path(__file__).resolve().parents[1]/"adapters/macos/bridge.py")
bridge=importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)

class MacBridgeTest(unittest.TestCase):
    def test_device_validation(self):
        sd=Mock()
        sd.query_hostapis.return_value=[{"name":"Core Audio"}]
        sd.query_devices.return_value=[dict(name=str(i),hostapi=0,max_input_channels=int(i<2),max_output_channels=int(i>=2)) for i in range(4)]
        bridge.validate(sd,(0,1,2,3))
        self.assertEqual(sd.check_input_settings.call_count,2)
        self.assertEqual(sd.check_output_settings.call_count,2)
        with self.assertRaises(ValueError):
            bridge.validate(sd,(0,0,2,3))
        with self.assertRaises(ValueError):
            bridge.validate(sd,(2,1,0,3))
    def test_processed_route_audio_never_passes_raw(self):
        inputs=[Mock(active=True,read_available=320),Mock(active=True,read_available=320)]
        original=b"\x01\x00"*(FRAME//2)
        for channel in inputs:channel.read.return_value=(original,False)
        outputs=[Mock(active=True,write_available=320),Mock(active=True,write_available=320)]
        for channel in outputs:channel.write.return_value=False
        processed=b"\x02\x00"*(FRAME//2)
        processor=Mock(routes=[Route("es","en","translate"),Route("en","es","captions")])
        processor.accept.side_effect=lambda ch,frame: b"" if ch==0 else frame
        processor.drain.return_value=[(0,processed)]
        checks=iter([False,True])
        bridge.loop(inputs,outputs,processor,lambda:next(checks))
        outputs[0].write.assert_called_once_with(processed)
        outputs[1].write.assert_called_once_with(original)
    def test_capture_overflow_stops(self):
        source=Mock(active=True,read_available=320*9)
        processor=Mock(routes=[Route("es","en","translate"),Route("en","es","captions")])
        with self.assertRaisesRegex(RuntimeError,"overflow"):
            bridge.loop([source,source],[],processor)
        processor.accept.assert_not_called()
