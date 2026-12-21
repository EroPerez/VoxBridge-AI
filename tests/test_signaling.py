import unittest
try:
    from aiohttp.test_utils import AioHTTPTestCase
    from voxbridge.signaling import Signaling
    from aiohttp import WSMsgType
except ImportError:
    Signaling=None
    AioHTTPTestCase=unittest.IsolatedAsyncioTestCase

@unittest.skipUnless(Signaling,"aiohttp optional signaling dependency unavailable")
class SignalingTest(AioHTTPTestCase):
    async def get_application(self):
        self.service=Signaling("a"*32)
        return self.service.app()
    async def test_real_websocket_negotiation_and_auth(self):
        response=await self.client.post("/rooms")
        self.assertEqual(response.status,403)
        response=await self.client.post("/rooms",headers={"Authorization":"Bearer "+"a"*32})
        self.assertEqual(response.status,201)
        room=await response.json()
        room_id=room["room"];tokens=room["credentials"]
        from aiohttp import WSServerHandshakeError
        with self.assertRaises(WSServerHandshakeError):
            await self.client.ws_connect(f"/rooms/{room_id}/caller",headers={"Authorization":"Bearer "+tokens["callee"]})
        a=await self.client.ws_connect(f"/rooms/{room_id}/caller",headers={"Authorization":"Bearer "+tokens["caller"]})
        b=await self.client.ws_connect(f"/rooms/{room_id}/callee",headers={"Authorization":"Bearer "+tokens["callee"]})
        self.assertEqual(await a.receive_json(timeout=2),{"type":"ready"})
        self.assertEqual(await b.receive_json(timeout=2),{"type":"ready"})
        offer={"type":"offer","sdp":"v=0\r\n"}
        await a.send_json(offer);self.assertEqual(await b.receive_json(timeout=2),offer)
        answer={"type":"answer","sdp":"v=0\r\n"}
        await b.send_json(answer);self.assertEqual(await a.receive_json(timeout=2),answer)
        ice={"type":"ice","candidate":"candidate:test","sdpMid":"audio","sdpMLineIndex":0}
        await a.send_json(ice);self.assertEqual(await b.receive_json(timeout=2),ice)
        await a.close()
        self.assertIn((await b.receive(timeout=3)).type,(WSMsgType.CLOSE,WSMsgType.CLOSED))
        await b.close()
        self.assertNotIn(room_id,self.service.rooms)
    async def test_no_arbitrary_relay(self):
        r=await self.client.post("/rooms",headers={"Authorization":"Bearer "+"a"*32})
        room=await r.json();name=room["room"]
        a=await self.client.ws_connect(f"/rooms/{name}/caller",headers={"Authorization":"Bearer "+room["credentials"]["caller"]})
        b=await self.client.ws_connect(f"/rooms/{name}/callee",headers={"Authorization":"Bearer "+room["credentials"]["callee"]})
        await a.receive_json(timeout=2);await b.receive_json(timeout=2)
        await a.send_json({"type":"audio","pcm":"data"})
        self.assertIn((await b.receive(timeout=3)).type,(WSMsgType.CLOSE,WSMsgType.CLOSED))
        await a.close();await b.close()
    async def test_mobile_assets_serve_the_home_and_call_pages(self):
        home=await self.client.get("/mobile/")
        self.assertEqual(home.status,200)
        body=await home.read()
        self.assertIn(b"Llamada VoxBridge",body)
        self.assertIn(b"listen.html#pair",body)
        self.assertEqual((await self.client.get("/mobile/call.html")).status,200)
        self.assertEqual((await self.client.get("/mobile/home.js")).status,200)
        self.assertEqual((await self.client.get("/mobile/no-such-file")).status,404)
    async def test_ca_route_serves_only_the_public_certificate(self):
        self.assertEqual((await self.client.get("/ca.crt")).status,404)
        import tempfile
        from pathlib import Path
        from aiohttp.test_utils import TestClient, TestServer
        from voxbridge.signaling import Signaling
        with tempfile.TemporaryDirectory() as tmp:
            ca=Path(tmp)/"ca.pem"
            ca.write_bytes(b"-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n")
            app=Signaling("b"*32,ca_path=ca).app()
            async with TestClient(TestServer(app)) as client:
                response=await client.get("/ca.crt")
                self.assertEqual(response.status,200)
                self.assertEqual(response.headers["Content-Type"],"application/x-x509-ca-cert")
                self.assertEqual(await response.read(),ca.read_bytes())
