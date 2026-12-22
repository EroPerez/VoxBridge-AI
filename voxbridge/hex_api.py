"""Authenticated local Hex /streams adapter, sequential phrase sessions.

Verified against the real Hex local API (apiVersion 2): creating a second
live stream is rejected upstream (409 stream-busy), so the duplex worker
serializes phrases; partialTranscripts is false upstream. Rejections carry
actionable codes (model-mismatch, stream-busy) mapped to clear errors, and
the discovery apiVersion is pinned fail-closed.
"""
import http.client
import json
import os
from pathlib import Path
import stat
import sys
from .providers import ProviderError

MAX_RESPONSE=2*1024*1024
SUPPORTED_API_VERSION=2
def discovery_path():
    if sys.platform=="darwin":return Path.home()/"Library/Application Support/hex/local-api.json"
    if sys.platform=="win32":return Path(os.environ["APPDATA"])/"hex/local-api.json"
    return Path(os.environ.get("XDG_DATA_HOME",Path.home()/".local/share"))/"hex/local-api.json"

class Hex:
    streams_audio=False  # transcription only; TTS is always local
    def __init__(self,cfg,base):
        path=(base/cfg["discovery"]).resolve() if cfg.get("discovery") else discovery_path()
        st=path.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_size>65536:raise ProviderError("Invalid Hex discovery file")
        if os.name!="nt" and (st.st_uid!=os.getuid() or st.st_mode&0o077):
            raise ProviderError("Hex discovery must be owner-only")
        d=json.loads(path.read_text(encoding="utf-8"))
        self.port=d.get("port");self.token=d.get("token")
        if not isinstance(self.port,int) or not 1<=self.port<=65535 or not isinstance(self.token,str) or not self.token or any(ord(c)<33 or ord(c)>126 for c in self.token):
            raise ProviderError("Invalid Hex discovery credentials")
        # Hex writes apiVersion as the string "2"; accept the integer form too.
        if isinstance(d.get("apiVersion"),bool) or str(d.get("apiVersion"))!=str(SUPPORTED_API_VERSION):
            raise ProviderError(f"Unsupported Hex local API version {d.get('apiVersion')!r}; this build is pinned to version {SUPPORTED_API_VERSION}")
        self.language=cfg.get("language","auto")
        if self.language not in ("auto","en","es"):raise ProviderError("Invalid Hex model language")
        caps=self.request("GET","/capabilities",None,None,200)
        if caps.get("streams") is not True:raise ProviderError("Hex live engine unavailable; enable local API and load a compatible model")
    def failure(self,status,data):
        """Map documented Hex rejection codes to actionable errors."""
        try:
            payload=json.loads(data) if data else None
        except ValueError:
            payload=None
        if isinstance(payload,dict):
            if payload.get("code")=="model-mismatch":
                return ProviderError("Hex loaded model targets a different language; align the Hex model with the configured VoxBridge language")
            if payload.get("code")=="stream-busy":
                return ProviderError("Hex live engine is busy with another stream; stop it and retry")
        return ProviderError(f"Hex request failed (HTTP {status})")

    def request(self,method,path,body,owner,status,content_type="application/json",kind=dict):
        c=http.client.HTTPConnection("127.0.0.1",self.port,timeout=18)
        headers={"Authorization":"Bearer "+self.token}
        if owner is not None:headers["X-Hex-Stream-Token"]=owner
        if body is not None:headers.update({"Content-Type":content_type,"Content-Length":str(len(body))})
        try:
            c.request(method,path,body=body,headers=headers)
            r=c.getresponse()
            data=r.read(MAX_RESPONSE+1)
            if r.status!=status or len(data)>MAX_RESPONSE:raise self.failure(r.status,data)
            if status==204:return {}
            value=json.loads(data)
            if not isinstance(value,kind):raise ProviderError("Invalid Hex JSON response")
            return value
        except (OSError,http.client.HTTPException,ValueError) as exc:
            raise ProviderError("Hex local API request failed") from exc
        finally:c.close()
    def transcribe(self,pcm,language):
        if self.language!="auto" and self.language!=language:raise ProviderError("Hex model language incompatible with route")
        if not pcm or len(pcm)%2 or len(pcm)>16000*2*60:raise ProviderError("Invalid Hex PCM")
        body=json.dumps({"sampleFormat":"s16le","sampleRate":16000,"language":self.language}).encode()
        created=self.request("POST","/streams",body,None,201)
        stream_id=created.get("id");owner=created.get("ownerToken")
        if not isinstance(stream_id,int) or stream_id<0 or not isinstance(owner,str) or not owner or any(ord(c)<33 or ord(c)>126 for c in owner):
            raise ProviderError("Invalid Hex stream credentials")
        path=f"/streams/{stream_id}"
        try:
            for offset in range(0,len(pcm),32000):
                self.request("POST",path+"/audio",pcm[offset:offset+32000],owner,204,"application/octet-stream")
            final=self.request("POST",path+"/finish",b"",owner,200)
            if not isinstance(final.get("text"),str):raise ProviderError("Hex final transcript missing")
            return final["text"].strip()
        except BaseException:
            try:self.request("POST",path+"/cancel",b"",owner,204)
            except Exception:pass
            raise
