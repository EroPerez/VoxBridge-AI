"""Optional, self-hosted two-peer WebRTC signaling; does not relay or record media."""
import argparse
import asyncio
from dataclasses import dataclass,field
import hmac
import ipaddress
import json
from pathlib import Path
import secrets
import ssl
import stat
import re
import time
from aiohttp import web,WSMsgType
from .pairing import Pairing, advertise
from .meeting_mic import MeetingMic, CableOutput, connect_mic
from .mobile_inference import MobileInference, parse_phrase, MAX_REQUEST

MAX_ROOMS=100
ROOM_TTL=20*60
MAX_MESSAGE=65536
MAX_MESSAGES=300

def validate_ice_servers(values):
    if not isinstance(values,list) or len(values)>4:
        raise ValueError("Invalid ICE server list")
    result=[]
    for item in values:
        if not isinstance(item,dict) or not set(item)<= {"urls","username","credential"}:
            raise ValueError("Invalid ICE server")
        urls=item.get("urls")
        if isinstance(urls,str):urls=[urls]
        if not isinstance(urls,list) or not 1<=len(urls)<=4 or any(not isinstance(url,str) or len(url)>512 or not re.fullmatch(r"(?:stun|stuns|turn|turns):[^\s]+",url) for url in urls):
            raise ValueError("Invalid ICE URLs")
        row={"urls":urls}
        for key in ("username","credential"):
            if key in item:
                if not isinstance(item[key],str) or not 1<=len(item[key])<=512:raise ValueError("Invalid ICE credential")
                row[key]=item[key]
        if any(url.startswith(("turn:","turns:")) for url in urls) and not all(k in row for k in ("username","credential")):
            raise ValueError("TURN credentials required")
        result.append(row)
    return result

@dataclass
class Room:
    tokens:dict
    expires:float
    sockets:dict=field(default_factory=dict)
    extra:bool=False
    state:str="waiting"
    consents:dict=field(default_factory=dict)
    infer_busy:set=field(default_factory=set)
    counts:dict=field(default_factory=lambda:{"caller":0,"callee":0})

class Signaling:
    def __init__(self,admin,clock=time.monotonic,inference=None,ice_servers=None,ca_path=None,meeting_mic=None):
        if not isinstance(admin,str) or len(admin)<32:raise ValueError("Admin token must have 32+ characters")
        self.meeting_mic=meeting_mic
        self.pairing=Pairing(self)
        self.mic_active=False
        self.admin=admin
        self.clock=clock
        self.rooms={}
        self.lock=asyncio.Lock()
        self.extra = None
        self.inference=inference
        self.ca_path=Path(ca_path) if ca_path else None
        self.ice_servers=validate_ice_servers(ice_servers or [])

    @staticmethod
    def authorized(request,secret):
        actual=request.headers.get("Authorization","").encode()
        return hmac.compare_digest(actual,("Bearer "+secret).encode())

    @staticmethod
    def peer_authorized(request,secret):
        if Signaling.authorized(request,secret):
            return True
        # Browser WebSocket API cannot set Authorization. The peer token is
        # carried in a subprotocol, never in the request URL or selected response protocol.
        protocols=[v.strip() for v in request.headers.get("Sec-WebSocket-Protocol","").split(",")]
        return "voxbridge.v1" in protocols and any(hmac.compare_digest(v.encode(),("vb."+secret).encode()) for v in protocols)

    @staticmethod
    def reply(data,status=200):
        return web.json_response(data,status=status,headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})

    async def create(self,request):
        if not self.authorized(request,self.admin):return self.reply({"error":"Forbidden"},403)
        listener = request.path == "/listeners"
        mic = request.path == "/meeting-mics"
        if mic and self.meeting_mic is None:
            return self.reply({"error":"Meeting microphone not enabled"},503)
        if (listener or mic) and self.inference is None:
            return self.reply({"error":"Private inference not enabled"},503)
        async with self.lock:
            roles = ("mic",) if mic else ("listener",) if listener else ("caller","callee")
            result = self.issue(roles, self.clock()+ROOM_TTL)
        if not result:return self.reply({"error":"Room capacity reached"},503)
        return self.reply(result,201)

    def issue(self, roles, expires):
        if len(self.rooms) >= MAX_ROOMS:
            return None
        room_id = secrets.token_urlsafe(24)
        tokens = {role: secrets.token_urlsafe(32) for role in roles}
        self.rooms[room_id] = Room(tokens, expires)
        return {"room": room_id, "credentials": tokens, "expires_in": ROOM_TTL}

    def detach_rooms(self, room_ids):
        """Caller holds self.lock. Invalidate all credentials before any I/O."""
        sockets = []
        for room_id in room_ids:
            room = self.rooms.pop(room_id, None)
            if room:
                sockets.extend(room.sockets.values())
        return sockets

    @staticmethod
    async def close_sockets(sockets):
        await asyncio.gather(*(socket.close(code=1000, message=b"Room ended")
                               for socket in sockets))

    async def remove(self, room_id):
        async with self.lock:
            sockets = self.detach_rooms((room_id,))
        await self.close_sockets(sockets)

    async def delete(self,request):
        if not self.authorized(request,self.admin):return self.reply({"error":"Forbidden"},403)
        await self.remove(request.match_info["room"])
        return self.reply({"closed":True})

    async def connect(self,request):
        role=request.match_info["role"]
        room_id=request.match_info["room"]
        if role not in ("caller","callee"):return self.reply({"error":"Forbidden"},403)
        socket=web.WebSocketResponse(max_msg_size=MAX_MESSAGE,heartbeat=20,autoping=True,compress=False,protocols=("voxbridge.v1",))
        async with self.lock:
            room=self.rooms.get(room_id)
            if not room or role not in room.tokens or room.expires<=self.clock() or not self.peer_authorized(request,room.tokens[role]) or role in room.sockets:
                return self.reply({"error":"Forbidden"},403)
            await asyncio.wait_for(socket.prepare(request),timeout=5)
            room.sockets[role]=socket
            room.consents[role]=request.query.get("processing")=="1"
            notify=len(room.sockets)==2
            if notify:room.state="ready"
        try:
            if notify:
                for peer in ("callee","caller"):
                    ready={"type":"ready"}
                    if self.inference is not None:
                        ready["processing"]=all(room.consents.get(r) for r in ("caller","callee"))
                    if self.ice_servers:ready["iceServers"]=self.ice_servers
                    await asyncio.wait_for(room.sockets[peer].send_json(ready),timeout=5)
            async for msg in socket:
                if msg.type!=WSMsgType.TEXT:break
                try:data=json.loads(msg.data)
                except (ValueError,TypeError):break
                if not isinstance(data,dict):break
                async with self.lock:
                    if room_id not in self.rooms or room.expires<=self.clock():break
                    room.counts[role]+=1
                    if room.counts[role]>MAX_MESSAGES:break
                    target=room.sockets.get("callee" if role=="caller" else "caller")
                    kind=data.get("type")
                    if kind=="end":break
                    if target is None:break
                    if kind=="offer" and role=="caller" and room.state=="ready":
                        if set(data)!={"type","sdp"} or not isinstance(data["sdp"],str) or not data["sdp"].startswith("v=0"):
                            break
                        room.state="offered"
                    elif kind=="answer" and role=="callee" and room.state=="offered":
                        if set(data)!={"type","sdp"} or not isinstance(data["sdp"],str) or not data["sdp"].startswith("v=0"):
                            break
                        room.state="answered"
                    elif kind=="ice" and room.state in ("offered","answered"):
                        if set(data)!={"type","candidate","sdpMid","sdpMLineIndex"} or not isinstance(data["candidate"],str) or len(data["candidate"])>4096:
                            break
                        if data["sdpMid"] is not None and (not isinstance(data["sdpMid"],str) or len(data["sdpMid"])>128):break
                        if data["sdpMLineIndex"] is not None and (type(data["sdpMLineIndex"]) is not int or not 0<=data["sdpMLineIndex"]<=64):break
                    else:break
                    await asyncio.wait_for(target.send_json(data),timeout=5)
        finally:
            # Remove once. Avoid awaiting a close on this handler's own socket.
            async with self.lock:
                old=self.rooms.pop(room_id,None)
                siblings=[ws for ws in old.sockets.values() if ws is not socket] if old else []
            for other in siblings:
                await other.close(code=1000,message=b"Peer disconnected")
        return socket

    async def infer(self,request):
        role=request.match_info["role"]
        room_id=request.match_info["room"]
        if self.inference is None:return self.reply({"error":"Private inference not enabled"},503)
        async with self.lock:
            room=self.rooms.get(room_id)
            if (not room or role not in room.tokens or room.expires <= self.clock()
                    or not self.authorized(request, room.tokens[role])):
                return self.reply({"error":"Invalid or expired invitation"},403)
            if role == "listener":
                if set(room.tokens) != {"listener"} or request.headers.get("X-Voice-Consent") != "yes":
                    return self.reply({"error":"Listener authorization required"},403)
            elif len(room.sockets)!=2 or not all(room.consents.get(r) for r in ("caller","callee")):
                return self.reply({"error":"Both participants must authorize private inference"},403)
            if request.method == "HEAD":
                return web.Response(status=204, headers={"Cache-Control":"no-store"})
            if role in room.infer_busy:return self.reply({"error":"One phrase per peer at a time"},429)
            room.infer_busy.add(role)
        try:
            try:route,pcm=parse_phrase(await request.json())
            except (ValueError,TypeError,KeyError):return self.reply({"error":"Invalid phrase"},400)
            try:result=await (self.extra if room.extra else self.inference).run(route,pcm)
            except Exception:return self.reply({"error":"Private inference failed or exceeded its deadline"},503)
            async with self.lock:
                if self.rooms.get(room_id) is not room or room.expires<=self.clock():
                    return self.reply({"error":"Room ended"},410)
            return self.reply(result)
        finally:
            async with self.lock:room.infer_busy.discard(role)

    async def mobile_asset(self,request):
        name=request.match_info.get("asset","index.html") or "index.html"
        assets={"pair.js":"text/javascript","listen.html":"text/html","listen.css":"text/css","listen.js":"text/javascript","index.html":"text/html","call.html":"text/html","home.js":"text/javascript","app.js":"text/javascript","audio.js":"text/javascript","capture.js":"text/javascript","style.css":"text/css"}
        if name not in assets:return self.reply({"error":"Not found"},404)
        path=Path(__file__).parent/"mobile"/name
        authority=request.host
        if not re.fullmatch(r"[A-Za-z0-9.\-:\[\]]{1,255}",authority):return self.reply({"error":"Invalid host"},400)
        return web.Response(body=path.read_bytes(),content_type=assets[name],headers={
            "Cache-Control":"no-store","X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer",
            "Content-Security-Policy":f"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self' wss://{authority} ws://{authority}; img-src data:; media-src 'self' blob:; worker-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            "Permissions-Policy":"microphone=(self), camera=()"
        })

    async def microphone(self,request):
        return await connect_mic(self,request)

    async def ca_cert(self,request):
        """Serve the public local CA so phones can install trust once. Public
        by definition; no key or secret is exposed here."""
        if self.ca_path is None:
            return self.reply({"error":"Not found"},404)
        return web.Response(body=self.ca_path.read_bytes(),content_type="application/x-x509-ca-cert",
                            headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})

    async def cleanup(self,app):
        if self.meeting_mic:
            try:
                await asyncio.to_thread(self.meeting_mic.open)
            except Exception:
                await asyncio.to_thread(self.meeting_mic.close)
                if self.extra is not None:self.extra.close()
                if self.inference is not None:self.inference.close()
                raise
        async def sweep():
            while True:
                await asyncio.sleep(5)
                await self.pairing.expire()
                for room_id,room in list(self.rooms.items()):
                    if room.expires<=self.clock():await self.remove(room_id)
        task=asyncio.create_task(sweep())
        yield
        task.cancel()
        try:await task
        except asyncio.CancelledError:pass
        for room_id in list(self.rooms):await self.remove(room_id)
        if self.inference is not None:self.inference.close()
        if self.extra is not None:self.extra.close()
        if self.meeting_mic:await asyncio.to_thread(self.meeting_mic.close)

    def app(self):
        app=web.Application(client_max_size=MAX_REQUEST)
        app.cleanup_ctx.append(self.cleanup)
        app.add_routes([web.post("/pair/{action}", self.pairing.handle),web.post("/meeting-mics", self.create),web.get("/meeting-mics/{room}",self.microphone),
                        web.post("/listeners",self.create),web.post("/rooms",self.create),web.delete("/rooms/{room}",self.delete),
                        web.get("/rooms/{room}/{role}",self.connect),web.post("/rooms/{room}/{role}/infer",self.infer),
                        web.head("/rooms/{room}/{role}/infer",self.infer),
                        web.get("/ca.crt",self.ca_cert),
                        web.get("/mobile/",self.mobile_asset),web.get("/mobile/{asset}",self.mobile_asset)])
        return app

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind",default="127.0.0.1")
    parser.add_argument("--port",type=int,default=9443)
    parser.add_argument("--admin-token-file",required=True)
    parser.add_argument("--tls-cert")
    parser.add_argument("--tls-key")
    parser.add_argument("--ice-config",help="Optional trusted STUN/TURN JSON file; no external discovery by default")
    parser.add_argument("--inference-config",help="Explicit local-only model profile for private mobile processing")
    parser.add_argument("--meeting-mic",action="store_true",help="Expose a translated microphone on this Linux desktop")
    parser.add_argument("--ca-pem",help="Optional public CA certificate served at /ca.crt for phone trust")
    parser.add_argument("--discover",action="store_true")
    parser.add_argument("--extra-profile")
    parser.add_argument("--meeting-output", nargs=2)
    args=parser.parse_args()
    if args.meeting_mic and not args.inference_config:
        parser.error("--meeting-mic requires --inference-config")
    address=ipaddress.ip_address(args.bind)
    if not 1<=args.port<=65535:parser.error("Invalid port")
    if not address.is_loopback and not (args.tls_cert and args.tls_key):
        parser.error("Non-loopback signaling requires a TLS certificate and private key")
    if bool(args.tls_cert)!=bool(args.tls_key):parser.error("TLS certificate and key must be supplied together")
    path=Path(args.admin_token_file)
    metadata=path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size>1024:parser.error("Invalid admin token file")
    import os
    if os.name!="nt" and (metadata.st_uid!=os.getuid() or metadata.st_mode&0o077):parser.error("Admin token file must be owner-only")
    token=path.read_text(encoding="utf-8").strip()
    tls=None
    if args.tls_cert:
        tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version=ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(args.tls_cert,args.tls_key)
    meeting_mic = None
    if args.meeting_mic:
        meeting_mic = CableOutput(*args.meeting_output) if args.meeting_output else MeetingMic()
    inference=MobileInference(args.inference_config) if args.inference_config else None
    ca_path=None
    if args.ca_pem:
        ca_path=Path(args.ca_pem)
        if not ca_path.is_file():parser.error("CA certificate file not found")
    ice_servers=[]
    if args.ice_config:
        ice_path=Path(args.ice_config)
        if ice_path.stat().st_size>16384:parser.error("ICE configuration too large")
        ice_servers=validate_ice_servers(json.loads(ice_path.read_text(encoding="utf-8")))
    service=Signaling(token,inference=inference,ice_servers=ice_servers,ca_path=ca_path,meeting_mic=meeting_mic)
    if args.extra_profile:
        try:
            service.extra = MobileInference(args.extra_profile)
        except Exception:
            if inference:inference.close()
            raise
    app=service.app()
    if args.discover and inference and address.version == 4 and address.is_private and not address.is_loopback:
        app.cleanup_ctx.append(lambda app: advertise(str(address), args.port, app))
    web.run_app(app,host=str(address),port=args.port,ssl_context=tls,access_log=None,print=None)
if __name__=="__main__":main()
