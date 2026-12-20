import asyncio
import unittest
from unittest.mock import Mock

try:
    from aiohttp.test_utils import AioHTTPTestCase
    from voxbridge.signaling import Signaling
except ImportError:
    Signaling = None
    AioHTTPTestCase = unittest.IsolatedAsyncioTestCase


@unittest.skipUnless(Signaling, "Install the signaling extra")
class PairingTest(AioHTTPTestCase):
    async def get_application(self):
        self.now = 0
        self.admin = "a"*32
        self.service = Signaling(self.admin, clock=lambda: self.now, inference=Mock())
        self.state = dict(session="call-1", sequence=10, profile="Local", captions=[])
        return self.service.app()

    async def post(self, action, token=None, expected=200, **fields):
        response = await self.client.post("/pair/" + action, json={**self.state, **fields},
                                          headers={"Authorization":"Bearer " + (token or self.admin)})
        self.assertEqual(response.status, expected, action)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        return await response.json()

    async def claim(self):
        invite = await self.post("invite")
        result = await self.post("claim", invite["token"])
        listing = await self.post("sync")
        self.assertNotIn(result["token"], str(listing))
        self.assertEqual(listing["devices"][0]["code"], result["code"])
        self.device = listing["devices"][0]["id"]
        return result["token"]

    async def test_single_use_and_expiration(self):
        await self.post("invite", "unknown", 403)
        token = (await self.post("invite"))["token"]
        self.now = 90
        await self.post("claim", token, 403)
        token = (await self.post("invite"))["token"]
        async def submit():
            response = await self.client.post("/pair/claim", headers={"Authorization":"Bearer "+token})
            return response.status
        self.assertEqual(sorted(await asyncio.gather(submit(), submit())), [200,403])
        self.now += 90
        self.assertEqual((await self.post("sync"))["devices"], [])

    async def test_scope_and_revocation(self):
        token = await self.claim()
        for action in ("listener","mic","invite","stop","sync","approve"):
            await self.post(action, token, 403)
        self.assertEqual(await self.post("status", token), {"pending":True})
        for scopes in ([], ["mic"], ["admin"]):
            await self.post("approve", expected=403, id=self.device, scopes=scopes)
        await self.post("approve", id=self.device, scopes=["listener"])
        await self.post("approve", expected=403, id=self.device, scopes=["stop"])
        result = await self.post("listener", token)
        self.assertEqual(await self.post("listener", token), result)
        room = result["pass"].split(".")[0]
        self.assertIn(room, self.service.rooms)
        await self.post("stop", token, 403)
        await self.post("mic", token, 403)
        await self.post("revoke", id=self.device)
        self.assertNotIn(room, self.service.rooms)
        await self.post("status", token, 403)

    async def test_only_future_captions_and_current_session(self):
        token = await self.claim()
        await self.post("approve", id=self.device, scopes=["captions","stop"])
        await self.post("sync", captions=[dict(id=10),dict(id=11)])
        status = await self.post("status", token)
        self.assertEqual(status["captions"], [dict(id=11)])
        await self.post("stop", token)
        self.assertTrue((await self.post("sync"))["stop"])
        self.assertFalse((await self.post("sync"))["stop"])
        await self.post("stop", token)
        self.assertFalse((await self.post("sync", session="other", captions=[dict(id=12)]))["stop"])
        self.assertEqual((await self.post("status", token))["captions"], [])
        await self.post("stop", token, 403)
        self.now = 6
        self.assertTrue((await self.post("status", token))["offline"])
        self.now = 1200
        await self.post("status", token, 403)

    async def test_mic_requires_permission_and_closes_on_leave(self):
        token = await self.claim()
        self.service.meeting_mic = Mock()
        await self.post("approve", id=self.device, scopes=["mic"])
        await self.post("listener", token, 403)
        result = await self.post("mic", token)
        self.assertEqual(len(result["pass"]), 76)
        await self.post("leave", token)
        self.assertFalse(self.service.rooms)
        await self.post("status", token, 403)
