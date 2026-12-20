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

    async def test_meeting_mic_permissions_and_exclusive_output(self):
        from aiohttp import WSServerHandshakeError
        from unittest.mock import AsyncMock
        admin = {"Authorization": "Bearer " + "a"*32}
        self.assertEqual((await self.client.post("/meeting-mics", headers=admin)).status, 503)
        self.service.meeting_mic = Mock(play=AsyncMock())
        self.assertEqual((await self.client.post("/meeting-mics")).status, 403)
        ticket = await (await self.client.post("/meeting-mics", headers=admin)).json()
        name = ticket["room"]
        path = "/meeting-mics/" + name
        auth = ("voxbridge.v1", "vb." + ticket["credentials"]["mic"])
        protocols = auth + ("vb.consent",)
        for invalid in (auth, ("voxbridge.v1","vb.consent","vb.invalid")):
            with self.assertRaises(WSServerHandshakeError):
                await self.client.ws_connect(path, protocols=invalid)
        listener = await (await self.client.post("/listeners", headers=admin)).json()
        with self.assertRaises(WSServerHandshakeError):
            await self.client.ws_connect("/meeting-mics/" + listener["room"],
                protocols=("voxbridge.v1","vb.consent","vb."+listener["credentials"]["listener"]))
        ws = await self.client.ws_connect(path, protocols=protocols)
        self.assertTrue((await ws.receive_json())["ready"])
        with self.assertRaises(WSServerHandshakeError):
            await self.client.ws_connect(path, protocols=protocols)
        await ws.send_json(phrase())
        self.assertEqual(await ws.receive_json(), {"original":"Hola","translated":"Hello"})
        self.service.meeting_mic.play.assert_awaited_once_with(self.providers.tts.speak.return_value)
        await ws.send_json(phrase("original"))
        await ws.receive(timeout=3)
        self.assertTrue(ws.closed)
        self.assertEqual(self.service.meeting_mic.play.await_count, 1)
        self.service.rooms[name].expires = 0
        with self.assertRaises(WSServerHandshakeError):
            await self.client.ws_connect(path, protocols=protocols)

    async def test_meeting_disconnect_cancels_audio(self):
        import asyncio
        started, stopped = asyncio.Event(), asyncio.Event()
        async def play(pcm):
            started.set()
            try:
                await asyncio.sleep(10)
            finally:
                stopped.set()
        self.service.meeting_mic = Mock(play=play)
        ticket = await (await self.client.post("/meeting-mics",
            headers={"Authorization":"Bearer "+"a"*32})).json()
        ws = await self.client.ws_connect("/meeting-mics/"+ticket["room"],
            protocols=("voxbridge.v1","vb.consent","vb."+ticket["credentials"]["mic"]))
        await ws.receive_json()
        await ws.send_json(phrase())
        await asyncio.wait_for(started.wait(), 2)
        await ws.close()
        await asyncio.wait_for(stopped.wait(), 2)

    async def test_listener_is_separate_and_expires(self):
        admin = {"Authorization": "Bearer " + "a"*32}
        self.assertEqual((await self.client.post("/listeners")).status, 403)
        response = await self.client.post("/listeners", headers=admin)
        self.assertEqual(response.status, 201)
        invitation = await response.json()
        self.assertEqual(list(invitation["credentials"]), ["listener"])
        name = invitation["room"]
        headers = {"Authorization": "Bearer " + invitation["credentials"]["listener"]}
        path = f"/rooms/{name}/listener/infer"
        self.assertEqual((await self.client.post(path, headers=headers, json=phrase())).status, 403)
        self.assertEqual((await self.client.head(path, headers=headers)).status, 403)
        headers["X-Voice-Consent"] = "yes"
        self.assertEqual((await self.client.head(path, headers=headers)).status, 204)
        self.assertEqual((await self.client.get(f"/rooms/{name}/caller", headers=headers)).status, 403)
        self.assertEqual((await self.client.post(path, headers=headers, json={})).status, 400)
        response = await self.client.post(path, headers=headers, json=phrase("captions"))
        self.assertEqual(response.status, 200)
        result = await response.json()
        self.assertEqual((result["original"], result["translated"], result["pcm"]), ("Hola","Hello",""))
        response = await self.client.post(path, headers=headers, json=phrase())
        self.assertTrue((await response.json())["pcm"])
        call = await (await self.client.post("/rooms", headers=admin)).json()
        caller = dict(headers, Authorization="Bearer " + call["credentials"]["caller"])
        for role in ("listener","caller"):
            url = "/rooms/" + call["room"] + "/" + role + "/infer"
            self.assertEqual((await self.client.post(url, headers=caller, json=phrase())).status, 403)
        self.service.rooms[name].expires = 0
        self.assertEqual((await self.client.post(path, headers=headers, json=phrase())).status, 403)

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
