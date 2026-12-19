import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from voxbridge.hex_api import Hex
from voxbridge.providers import ProviderError

class HexTests(unittest.TestCase):
    def instance(self,request):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"local-api.json";p.write_text('{"port":12345,"token":"test-token","apiVersion":2}')
            p.chmod(0o600)
            with patch.object(Hex,"request",lambda self,*args:request(*args)):
                h=Hex({"discovery":str(p)},Path(d))
            h.request=request
            return h
    def test_phrase_protocol(self):
        calls=[]
        def request(*args):
            calls.append(args)
            if args[1]=="/capabilities":return {"streams":True}
            if args[1]=="/streams":return {"id":5,"ownerToken":"owner"}
            if args[1].endswith("/finish"):return {"text":"Hello"}
            return {}
        h=self.instance(request)
        self.assertEqual(h.transcribe(bytes(64000),"en"),"Hello")
        self.assertEqual([x[1] for x in calls],["/capabilities","/streams","/streams/5/audio","/streams/5/audio","/streams/5/finish"])
        self.assertEqual(calls[2][3],"owner")
        self.assertEqual(calls[2][5],"application/octet-stream")
    def test_cancel_on_error(self):
        calls=[]
        def request(*args):
            calls.append(args[1])
            if args[1]=="/capabilities":return {"streams":True}
            if args[1]=="/streams":return {"id":5,"ownerToken":"owner"}
            if args[1].endswith("/audio"):raise ProviderError("error")
            return {}
        h=self.instance(request)
        with self.assertRaises(ProviderError):h.transcribe(bytes(640),"es")
        self.assertEqual(calls[-1],"/streams/5/cancel")
    @unittest.skipIf(os.name=="nt","POSIX permissions")
    def test_reject_insecure_discovery(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"local-api.json";p.write_text("{}");p.chmod(0o644)
            with self.assertRaises(ProviderError):Hex({"discovery":str(p)},Path(d))

    def test_string_api_version_accepted(self):
        # Real Hex writes apiVersion as the string "2".
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"local-api.json";p.write_text('{"port":12345,"token":"t","apiVersion":"2"}');p.chmod(0o600)
            with patch.object(Hex,"request",return_value={"streams":True}):
                Hex({"discovery":str(p)},Path(d))

    def test_unsupported_api_version_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"local-api.json"
            for discovery in ('{"port":12345,"token":"t","apiVersion":1}',
                              '{"port":12345,"token":"t","apiVersion":3}',
                              '{"port":12345,"token":"t","apiVersion":"3"}',
                              '{"port":12345,"token":"t","apiVersion":true}',
                              '{"port":12345,"token":"t"}'):
                p.write_text(discovery);p.chmod(0o600)
                with self.assertRaisesRegex(ProviderError,"pinned to version 2"):
                    Hex({"discovery":str(p)},Path(d))

    def test_actionable_rejections(self):
        def request(*args):
            if args[1]=="/capabilities":return {"streams":True}
            return {}
        h=self.instance(request)
        mismatch=h.failure(409,b'{"code":"model-mismatch","language":"es","model":"parakeet_v3"}')
        self.assertIn("different language",str(mismatch))
        busy=h.failure(409,b'{"code":"stream-busy"}')
        self.assertIn("busy with another stream",str(busy))
        self.assertEqual(str(h.failure(500,b"oops")),"Hex request failed (HTTP 500)")
        self.assertEqual(str(h.failure(502,b'{"code":"other"}')),"Hex request failed (HTTP 502)")
