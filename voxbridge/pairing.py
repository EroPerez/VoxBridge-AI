"""Ephemeral device grants on the private HTTPS signaling service."""
import secrets
from dataclasses import dataclass, field

from aiohttp import web


# Grants approved as "hasta revocar" keep their transport rooms on a long
# horizon; revoking the device detaches them in one critical section.
UNLIMITED_HORIZON = 30 * 24 * 3600


@dataclass
class Device:
    token: str
    code: str
    expires: float | None
    scopes: list = field(default_factory=list)
    rooms: dict = field(default_factory=dict)
    session: str = ""
    after: int = 0
    stopping: bool = False
    ttl: int | None = None


class Pairing:
    def __init__(self, server):
        self.server = server
        self.devices = {}
        self.invite = None
        self.snapshot = {}
        self.updated = float("-inf")

    async def revoke(self, key):
        # Detach every pass and the grant in one critical section. Socket
        # finalizers also acquire this lock, so close only after releasing it.
        async with self.server.lock:
            device = self.devices.pop(key, None)
            if device is None:
                return
            sockets = self.server.detach_rooms(device.rooms.values())
        await self.server.close_sockets(sockets)

    async def expire(self):
        if self.invite and self.server.clock() >= self.invite[1]:
            self.invite = None
        for key, device in list(self.devices.items()):
            if device.expires is not None and self.server.clock() >= device.expires:
                await self.revoke(key)
        if self.server.clock() - self.updated > 5:
            self.snapshot = {}

    async def handle(self, request):
        server = self.server
        reply = server.reply
        denied = lambda: reply({"error": "Acceso denegado o caducado"}, 403)
        if server.inference is None:
            return denied()
        action = request.match_info["action"]
        admin = action in ("invite", "approve", "sync", "revoke", "cancel", "renew")
        if admin and not server.authorized(request, server.admin):
            return denied()
        if admin:
            try:
                data = await request.json()
            except (ValueError, web.HTTPException):
                return denied()
            if not isinstance(data, dict):
                return denied()
        await self.expire()
        now = server.clock()
        if admin:
            key = data.get("id", "")
            if not isinstance(key, str):
                return denied()
            if action == "invite":
                token = secrets.token_urlsafe(32)
                self.invite = (token, now + 90)
                return reply({"token": token})
            if action == "cancel":
                self.invite = None
                return reply({})
            if action == "revoke":
                await self.revoke(key)
                return reply({})
            if action == "renew":
                device = self.devices.get(key)
                # Renewing only makes sense while the grant has a TTL; an
                # "until revoked" grant never expires on its own.
                if device is None or not device.scopes or device.ttl is None:
                    return denied()
                device.expires = now + device.ttl
                return reply({})
            if action == "approve":
                device = self.devices.get(key)
                scopes = data.get("scopes")
                allowed = ["listener", "captions", "stop"]
                if server.meeting_mic is not None:
                    allowed.append("mic")
                ttl = data.get("ttl", 1200)
                if ttl is not None and (isinstance(ttl, bool) or ttl not in (1200, 3600)):
                    return denied()
                if (not device or device.scopes or not isinstance(scopes, list)
                        or not scopes or any(s not in allowed for s in scopes)):
                    return denied()
                device.session = data["session"]
                if not device.session and ("stop" in scopes or "captions" in scopes):
                    return denied()
                device.after = data["sequence"]
                device.scopes = scopes
                device.ttl = ttl
                device.expires = now + ttl if ttl is not None else None
                return reply({})
            self.snapshot = data
            self.updated = now
            devices = []
            stop = False
            for key, device in self.devices.items():
                devices.append(dict(id=key, code=device.code, scopes=device.scopes, ttl=device.ttl,
                                    seconds=None if device.expires is None
                                    else int(device.expires - now)))
                if device.stopping and device.session == data["session"]:
                    stop = True
                # A lost sync reply must not consume the request. Studio
                # stops advertising the session once it begins stopping.
                if device.session != data["session"]:
                    device.stopping = False
            return reply(dict(devices=devices, invited=bool(self.invite),
                              canCaption=data.get("route", {}).get("enabled", False), active=data["session"], stop=stop,
                              share=any("captions" in d.scopes and d.session == data["session"]
                                        for d in self.devices.values())))

        if action == "claim":
            if (not self.invite or now >= self.invite[1] or len(self.devices) >= 8
                    or not server.authorized(request, self.invite[0])):
                return denied()
            self.invite = None
            device = Device(secrets.token_urlsafe(32), f"{secrets.randbelow(1000000):06}", now + 90)
            self.devices[secrets.token_urlsafe(16)] = device
            return reply(dict(token=device.token, code=device.code))

        for key, device in self.devices.items():
            if server.authorized(request, device.token):
                break
        else:
            if action in ("leave", "status"):
                return reply({"error": "Acceso caducado", "expired": True}, 403)
            return denied()
        if action == "leave":
            await self.revoke(key)
            return reply({})
        state = self.snapshot
        live = bool(device.session and device.session == state.get("session"))
        if action == "status":
            if not device.scopes:
                return reply({"pending": True})
            if not state:
                return reply({"offline": True})
            captions = []
            if live and "captions" in device.scopes:
                captions = [c for c in state["captions"] if c["id"] > device.after]
            audio = "listener" in device.scopes or "mic" in device.scopes
            return reply(dict(profile=state["profile"] if audio else "",
                              profiles=state.get("profiles", [state["profile"]]) if audio else [],
                              route=state.get("route", {}) if live and "captions" in device.scopes else {},
                              scopes=device.scopes, live=live,
                              captions=captions, ttl=device.ttl,
                              seconds=None if device.expires is None
                              else int(device.expires - now)))
        if not state or action not in device.scopes:
            return denied()
        if action == "stop" and live:
            device.stopping = True
            return reply({"queued": True})
        if action in ("listener", "mic"):
            profile = request.query.get("profile", "0")
            if profile not in ("0", "1") or (profile == "1" and server.extra is None):
                return denied()
            async with server.lock:
                if (self.devices.get(key) is not device
                        or (device.expires is not None and device.expires <= server.clock())):
                    return denied()
                slot = action + profile
                room_id = device.rooms.get(slot)
                room = server.rooms.get(room_id)
                if room is None:
                    horizon = device.expires if device.expires is not None \
                        else server.clock() + UNLIMITED_HORIZON
                    result = server.issue((action,), horizon)
                    if not result:
                        return reply({"error": "Servidor ocupado"}, 503)
                    room_id = device.rooms[slot] = result["room"]
                    room = server.rooms[room_id]
                    room.extra = profile == "1"
                return reply({"pass": room_id + "." + room.tokens[action]})
        return denied()


async def advertise(address, port, app):
    """Advertise only the selected LAN interface, never the invitation."""
    import socket
    from zeroconf import ServiceInfo
    from zeroconf.asyncio import AsyncZeroconf
    service = "_voxbridge._tcp.local."
    info = ServiceInfo(service, f"VoxBridge-{address}.{service}",
                       addresses=[socket.inet_aton(address)], port=port,
                       server=f"voxbridge-{address.replace('.', '-')}.local.")
    discovery = None
    try:
        try:
            discovery = AsyncZeroconf(interfaces=[address])
            await discovery.async_register_service(info, allow_name_change=True)
        except OSError:
            pass  # Networks blocking multicast still support QR and manual entry.
        yield
    finally:
        if discovery:
            try:
                await discovery.async_unregister_service(info)
            finally:
                await discovery.async_close()
