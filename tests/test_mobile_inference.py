import base64
import unittest
import sys
import shutil
import subprocess
from unittest.mock import Mock
from voxbridge.pipeline import Route
from voxbridge.providers import Providers,Flite
from voxbridge.mobile_inference import MobileInference,parse_phrase
try:
    from aiohttp.test_utils import AioHTTPTestCase
    from voxbridge.signaling import Signaling
except ImportError:
    Signaling=None
    AioHTTPTestCase=unittest.IsolatedAsyncioTestCase

PCM=b"\x00\x10"*320*8

def phrase(mode="translate",source="es",target="en"):
    return {"source":source,"target":target,"mode":mode,"pcm":base64.b64encode(PCM).decode()}

class PhraseTest(unittest.TestCase):
    def test_strict_pcm_contract(self):
        r,pcm=parse_phrase(phrase())
        self.assertEqual((r,pcm),(Route("es","en","translate"),PCM))
        for data in ({**phrase(),"pcm":"not base64"},{**phrase(),"pcm":base64.b64encode(b"a").decode()},phrase("original"),phrase("translate","en","en")):
            with self.assertRaises((ValueError,TypeError)):parse_phrase(data)

@unittest.skipUnless(Signaling,"aiohttp unavailable")
class MobileEndpointTest(AioHTTPTestCase):
    async def get_application(self):
        asr=Mock();asr.transcribe.return_value="Hola"
        translator=Mock();translator.translate.return_value="Hello"
        tts=Mock();tts.speak.return_value=b"\x01\x00"*1600
        self.providers=Providers(asr,translator,tts)
        self.service=Signaling("a"*32,inference=MobileInference(providers=self.providers))
        return self.service.app()

    async def room(self,consents=(True,True)):
        r=await self.client.post("/rooms",headers={"Authorization":"Bearer "+"a"*32})
        invitation=await r.json();name=invitation["room"];tokens=invitation["credentials"]
        sockets=[]
        for role,consent in zip(("caller","callee"),consents):
            ws=await self.client.ws_connect(f"/rooms/{name}/{role}?processing={int(consent)}",
                protocols=("voxbridge.v1","vb."+tokens[role]))
            self.assertEqual(ws.protocol,"voxbridge.v1")
            sockets.append(ws)
        for ws in sockets:self.assertEqual(await ws.receive_json(timeout=2),{"type":"ready","processing":all(consents)})
        return name,tokens,sockets

    async def test_consent_token_and_processed_output(self):
        name,tokens,sockets=await self.room()
        endpoint=f"/rooms/{name}/caller/infer"
        r=await self.client.post(endpoint,json=phrase(),headers={"Authorization":"Bearer "+tokens["callee"]})
        self.assertEqual(r.status,403)
        r=await self.client.post(endpoint,json=phrase(),headers={"Authorization":"Bearer "+tokens["caller"]})
        self.assertEqual(r.status,200)
        result=await r.json()
        self.assertEqual(result["original"],"Hola")
        self.assertEqual(result["translated"],"Hello")
        self.assertEqual(base64.b64decode(result["pcm"]),b"\x01\x00"*1600)
        self.providers.tts.speak.assert_called_once_with("Hello","en")
        r=await self.client.post(endpoint,json=phrase("captions"),headers={"Authorization":"Bearer "+tokens["caller"]})
        self.assertEqual((await r.json())["pcm"],"")
        for ws in sockets:await ws.close()
        r=await self.client.post(endpoint,json=phrase(),headers={"Authorization":"Bearer "+tokens["caller"]})
        self.assertEqual(r.status,403)

    async def test_real_synthesis_over_authenticated_http(self):
        if not sys.platform.startswith("linux") or not shutil.which("ffmpeg"):
            self.skipTest("Flite unavailable")
        if " flite " not in subprocess.run(["ffmpeg","-filters"],capture_output=True,text=True).stdout:
            self.skipTest("FFmpeg Flite unavailable")
        self.providers.tts=Flite()
        name,tokens,sockets=await self.room()
        r=await self.client.post(f"/rooms/{name}/caller/infer",json=phrase(),headers={"Authorization":"Bearer "+tokens["caller"]})
        self.assertEqual(r.status,200)
        result=await r.json()
        audio=base64.b64decode(result["pcm"])
        self.assertGreater(len(audio),4000)
        self.assertTrue(any(audio))
        for ws in sockets:await ws.close()

    async def test_both_must_consent(self):
        name,tokens,sockets=await self.room((True,False))
        r=await self.client.post(f"/rooms/{name}/caller/infer",json=phrase(),headers={"Authorization":"Bearer "+tokens["caller"]})
        self.assertEqual(r.status,403)
        self.providers.asr.transcribe.assert_not_called()
        for ws in sockets:await ws.close()

    async def test_mobile_assets_and_security_headers(self):
        r=await self.client.get("/mobile/")
        self.assertEqual(r.status,200)
        self.assertIn("VoxBridge",await r.text())
        self.assertIn("frame-ancestors 'none'",r.headers["Content-Security-Policy"])
        self.assertEqual((await self.client.get("/mobile/app.js")).status,200)
        self.assertEqual((await self.client.get("/mobile/secret")).status,404)
