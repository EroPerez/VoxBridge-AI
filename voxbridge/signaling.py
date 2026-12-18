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
import time
from aiohttp import web,WSMsgType

MAX_ROOMS=100
ROOM_TTL=20*60
MAX_MESSAGE=65536
MAX_MESSAGES=300

@dataclass
class Room:
    tokens:dict
    expires:float
    sockets:dict=field(default_factory=dict)
    state:str="waiting"
    counts:dict=field(default_factory=lambda:{"caller":0,"callee":0})

class Signaling:
    def __init__(self,admin,clock=time.monotonic):
        if not isinstance(admin,str) or len(admin)<32:raise ValueError("Admin token must have 32+ characters")
        self.admin=admin
        self.clock=clock
        self.rooms={}
        self.lock=asyncio.Lock()

    @staticmethod
    def authorized(request,secret):
        actual=request.headers.get("Authorization","").encode()
        return hmac.compare_digest(actual,("Bearer "+secret).encode())

    @staticmethod
    def reply(data,status=200):
        return web.json_response(data,status=status,headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})

    async def create(self,request):
        if not self.authorized(request,self.admin):return self.reply({"error":"Forbidden"},403)
        async with self.lock:
            if len(self.rooms)>=MAX_ROOMS:return self.reply({"error":"Room capacity reached"},503)
            room_id=secrets.token_urlsafe(24)
            tokens={role:secrets.token_urlsafe(32) for role in ("caller","callee")}
            self.rooms[room_id]=Room(tokens,self.clock()+ROOM_TTL)
        return self.reply({"room":room_id,"credentials":tokens,"expires_in":ROOM_TTL},201)

    async def remove(self,room_id):
        async with self.lock:
            room=self.rooms.pop(room_id,None)
            sockets=list(room.sockets.values()) if room else []
        for socket in sockets:
            # Close outside the lock to allow handler finalization.
            await socket.close(code=1000,message=b"Room ended")

    async def delete(self,request):
        if not self.authorized(request,self.admin):return self.reply({"error":"Forbidden"},403)
        await self.remove(request.match_info["room"])
        return self.reply({"closed":True})

    async def connect(self,request):
        role=request.match_info["role"]
        room_id=request.match_info["room"]
        if role not in ("caller","callee"):return self.reply({"error":"Forbidden"},403)
        socket=web.WebSocketResponse(max_msg_size=MAX_MESSAGE,heartbeat=20,autoping=True,compress=False)
        async with self.lock:
            room=self.rooms.get(room_id)
            if not room or room.expires<=self.clock() or not self.authorized(request,room.tokens[role]) or role in room.sockets:
                return self.reply({"error":"Forbidden"},403)
            await asyncio.wait_for(socket.prepare(request),timeout=5)
            room.sockets[role]=socket
            notify=len(room.sockets)==2
            if notify:room.state="ready"
        try:
            if notify:
                for peer in ("callee","caller"):
                    await asyncio.wait_for(room.sockets[peer].send_json({"type":"ready"}),timeout=5)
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

    async def cleanup(self,app):
        async def sweep():
            while True:
                await asyncio.sleep(5)
                for room_id,room in list(self.rooms.items()):
                    if room.expires<=self.clock():await self.remove(room_id)
        task=asyncio.create_task(sweep())
        yield
        task.cancel()
        try:await task
        except asyncio.CancelledError:pass
        for room_id in list(self.rooms):await self.remove(room_id)

    def app(self):
        app=web.Application(client_max_size=MAX_MESSAGE)
        app.cleanup_ctx.append(self.cleanup)
        app.add_routes([web.post("/rooms",self.create),web.delete("/rooms/{room}",self.delete),
                        web.get("/rooms/{room}/{role}",self.connect)])
        return app

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind",default="127.0.0.1")
    parser.add_argument("--port",type=int,default=9443)
    parser.add_argument("--admin-token-file",required=True)
    parser.add_argument("--tls-cert")
    parser.add_argument("--tls-key")
    args=parser.parse_args()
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
    web.run_app(Signaling(token).app(),host=str(address),port=args.port,ssl_context=tls,access_log=None,print=None)
if __name__=="__main__":main()
