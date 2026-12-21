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

    async def test_ttl_selection_and_renew(self):
        token = await self.claim()
        await self.post("approve", expected=403, id=self.device, scopes=["listener"], ttl=999)
        await self.post("approve", expected=403, id=self.device, scopes=["listener"], ttl=True)
        await self.post("approve", id=self.device, scopes=["listener"], ttl=3600)
        listing = await self.post("sync")
        self.assertEqual(listing["devices"][0]["ttl"], 3600)
        self.assertEqual(listing["devices"][0]["seconds"], 3600)
        self.now = 1200
        await self.post("renew", id=self.device)
        self.assertEqual((await self.post("sync"))["devices"][0]["seconds"], 3600)
        self.now += 3599
        await self.post("sync")  # Refresh the snapshot Studio publishes.
        self.assertEqual((await self.post("status", token))["scopes"], ["listener"])
        self.now += 2
        await self.post("status", token, 403)

    async def test_until_revoke_grant_never_expires_on_its_own(self):
        token = await self.claim()
        await self.post("approve", id=self.device, scopes=["listener"], ttl=None)
        device = (await self.post("sync"))["devices"][0]
        self.assertIsNone(device["ttl"])
        self.assertIsNone(device["seconds"])
        self.now = 10 ** 9
        await self.post("sync")  # Keep the snapshot fresh across the clock jump.
        status = await self.post("status", token)
        self.assertEqual(status["scopes"], ["listener"])
        self.assertIsNone(status["seconds"])
        await self.post("renew", expected=403, id=self.device)
        room = await self.post("listener", token)
        self.assertIn(room["pass"].split(".")[0], self.service.rooms)
        await self.post("revoke", id=self.device)
        self.assertFalse(self.service.rooms)

    async def test_only_future_captions_and_current_session(self):
        token = await self.claim()
        await self.post("approve", id=self.device, scopes=["captions","stop"])
        await self.post("sync", captions=[dict(id=10),dict(id=11)])
        status = await self.post("status", token)
        self.assertEqual(status["captions"], [dict(id=11)])
        await self.post("stop", token)
        self.assertTrue((await self.post("sync"))["stop"])
        # Discard the first reply. The original session must still stop.
        self.assertTrue((await self.post("sync"))["stop"])
        self.assertFalse((await self.post("sync", session="other", captions=[dict(id=12)]))["stop"])
        self.assertEqual((await self.post("status", token))["captions"], [])
        await self.post("stop", token, 403)
        self.now = 6
        self.assertTrue((await self.post("status", token))["offline"])
        self.now = 1200
        await self.post("status", token, 403)

    async def test_all_passes_retired_before_first_socket_closes(self):
        token = await self.claim()
        self.service.extra = Mock()
        await self.post("approve", id=self.device, scopes=["listener"])
        first = await self.post("listener", token)
        await self.post("listener?profile=1", token)
        self.assertEqual(len(self.service.rooms), 2)
        started, release = asyncio.Event(), asyncio.Event()

        async def close(**kwargs):
            started.set()
            await release.wait()

        room = self.service.rooms[first["pass"].split(".")[0]]
        room.sockets["listener"] = Mock(close=close)
        leaving = asyncio.create_task(self.post("leave", token))
        try:
            await asyncio.wait_for(started.wait(), 3)
            await asyncio.wait_for(self.post("revoke", id=self.device), 3)
            self.assertFalse(self.service.rooms)
            self.assertTrue((await self.post("leave", token, 403))["expired"])
            await self.post("listener", token, 403)
        finally:
            release.set()
            await leaving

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

    async def test_optional_profile_is_scoped_to_its_own_room(self):
        import base64
        from unittest.mock import AsyncMock
        token = await self.claim()
        await self.post("approve", id=self.device, scopes=["listener"])
        await self.post("listener?profile=1", token, 403)
        self.service.extra = Mock(run=AsyncMock(return_value={"translated": "Hola"}))
        await self.post("listener?profile=2", token, 403)
        first = await self.post("listener", token)
        second = await self.post("listener?profile=1", token)
        self.assertNotEqual(first, second)
        room, key = second["pass"].split(".")
        response = await self.client.post(f"/rooms/{room}/listener/infer",
            headers={"Authorization":"Bearer "+key, "X-Voice-Consent":"yes"},
            json=dict(mode="translate",source="en",target="es",
                      pcm=base64.b64encode(bytes(320*16)).decode()))
        self.assertEqual(await response.json(), {"translated":"Hola"})
        self.service.extra.run.assert_awaited_once()
        self.service.inference.run.assert_not_called()
        await self.post("revoke", id=self.device)
        self.assertFalse(self.service.rooms)

    async def test_cable_outputs_never_use_the_system_default(self):
        from unittest.mock import AsyncMock, patch
        from voxbridge.meeting_mic import CableOutput
        import sys
        audio = Mock()
        audio.query_devices.return_value = {"name":"BlackHole 2ch", "hostapi":0}
        audio.query_hostapis.return_value = {"name":"Core Audio"}
        with patch.dict(sys.modules, {"sounddevice":audio}), patch.object(sys, "platform", "darwin"):
            with self.assertRaises(RuntimeError):
                CableOutput("4","Removed cable").open()
            audio.RawOutputStream.assert_not_called()
            cable = CableOutput("4","BlackHole 2ch")
            cable.open()
            await cable.play(bytes(640))
            cable.close()
            self.assertEqual(audio.RawOutputStream.call_args.kwargs["device"],4)
            audio.RawOutputStream.return_value.write.assert_called_once_with(bytes(640))
            audio.RawOutputStream.return_value.close.assert_called_once()
        with patch.object(sys,"platform","win32"), patch("pathlib.Path.is_file",return_value=True), \
                patch("asyncio.create_subprocess_exec",new_callable=AsyncMock) as run:
            proc = Mock(returncode=0,communicate=AsyncMock())
            run.return_value = proc
            cable = CableOutput("endpoint-id","CABLE Input")
            cable.open()
            await cable.play(bytes(640))
            self.assertEqual(run.call_args.args[1:], ("meeting-output","endpoint-id"))
            proc.communicate.assert_awaited_once_with(bytes(640))
