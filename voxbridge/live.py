"""Bounded subprocess worker for live phrase interpretation."""
import multiprocessing as mp
import json
import queue
import re
import struct
import time
from .pipeline import Route,Segmenter,process_stream,SILENCE_FRAMES,MAX_SEGMENT_FRAMES
from .providers import Cloud,CLOUD_TIMEOUT,load_config,load_providers,ProviderError,TemporaryProviderError,cuts_at_pause
from .vad import load_detectors

MAX_AGE=20
MAX_QUEUE=4
# Reserve space for complete phrases ahead of optional previews.
PARTIAL_HEADROOM=2
# A full queue means content arrives faster than it can be interpreted (a
# video or music has no pauses). The newest phrase is skipped and reported;
# the session only stops when the worker makes no progress for this long.
STALL_SECONDS=MAX_AGE+15

def safe_detail(exc,limit=160):
    """Curated ProviderError text only; other exception types never leak their message."""
    if not isinstance(exc,ProviderError):return ""
    text=re.sub(r"(?:[A-Za-z]:)?[\\/][^\s:;,)\"']+","<ruta>",str(exc))
    return " ".join(text.split())[:limit]


def safe_text(text):
    """Strip terminal control characters from untrusted ASR and translation."""
    return "".join(c for c in text if c.isprintable() or c==" ")

def worker(config,cloud,routes,requests,results,max_age=MAX_AGE):
    try:
        needs=set()
        for r in routes:
            if r.mode not in ("original","mute"):
                needs.add("asr")
                if r.source!=r.target:needs.add("translator")
                if r.mode in ("translate","normalize"):needs.add("tts")
        p=load_providers(config,cloud,needs)
        # Declare the real capabilities so diagnostics never overstate them:
        # only a streaming TTS contract can start audio before the phrase ends.
        tts=getattr(p,"tts",None)
        def _name(obj):
            if obj is None:return "none"
            n=type(obj).__name__
            if getattr(obj,"external",False) is True:return "cloud"
            return "cloud" if n=="Cloud" else "hex" if n=="Hex" else "local"
        route_info={"asr":_name(getattr(p,"asr",None)),
                    "translator":_name(getattr(p,"translator",None)),
                    "tts":_name(tts),
                    "tts_streaming":bool(getattr(tts,"streams_audio",False))}
        server=getattr(p,"s2s",None)
        if server is not None:route_info["s2st"]=_name(server)
        # Partial captions need a local transcriber.
        results.put(("ready",isinstance(getattr(p,"asr",None),Cloud) or (server is not None and p.asr is None),
                     bool(getattr(tts,"streams_audio",False)),route_info),timeout=2)
        failures=0
        resume_at=0
        while True:
            job=requests.get()
            if job is None:break
            kind,ch,created,pcm,*rest=job
            tail_ms=rest[0] if rest else 0
            if kind=="partial":
                # Best effort: stale, full-queue or failed partials never stop
                # the session — the phrase segment carries the real contract.
                if time.monotonic()-created>max_age:continue
                try:
                    text=p.asr.transcribe(pcm,routes[ch].source).strip()
                    if text:
                        try:results.put(("partial",ch,created,text),timeout=1)
                        except queue.Full:pass
                except Exception:pass
                continue
            if time.monotonic()<resume_at:
                results.put(("unavailable",ch,created),timeout=2)
                continue
            try:
                _phrase(p,routes[ch],ch,created,pcm,results,max_age,tail_ms)
            except Exception:
                # A phrase-level failure (a local TTS hiccup, a bad decode,
                # an engine bug) must not take the call down: back off and
                # keep the audio devices alive. Only initialization failures
                # or a dead worker stop the session.
                failures=min(failures+1,6)
                if failures>1:resume_at=time.monotonic()+2**(failures-2)
                results.put(("unavailable",ch,created),timeout=2)
            else:
                failures=0
    except Exception as exc:
        # Never put raw audio or provider exception text into diagnostics.
        try:results.put(("error",type(exc).__name__,safe_detail(exc)),timeout=1)
        except queue.Full:pass

def _phrase(p,route,ch,created,pcm,results,max_age,tail_ms=0):
    """``tail_ms`` is the silence already waited before dispatch. The reported
    latencies start at the end of speech, so they include it."""
    deadline=created+max_age
    now=time.monotonic()
    if now<=deadline:
        metrics={"endpoint_ms":tail_ms,"queue_ms":round((now-created)*1000,1),"input_ms":round(len(pcm)/32,1)}
        total=0
        for original,translation,chunk in process_stream(p,pcm,route,metrics,deadline=deadline):
            if time.monotonic()>deadline:break
            if chunk is None:
                results.put(("text",ch,created,original,translation,dict(metrics)),timeout=2)
            elif chunk:
                if not total:
                    # End of speech to the first PCM ready for playback.
                    metrics["first_audio_ms"]=round((time.monotonic()-created)*1000+tail_ms,1)
                total+=len(chunk)
                results.put(("chunk",ch,created,chunk),timeout=2)
        if time.monotonic()<=deadline:
            metrics["output_ms"]=round(total/32,1)
            results.put(("done",ch,created,dict(metrics)),timeout=2)
            return
    results.put(("canceled",ch,created,round((time.monotonic()-created)*1000+tail_ms,1)),timeout=2)

class AudioChunk(tuple):
    """``(channel, pcm)`` tuple carrying the phrase token it belongs to."""
    def __new__(cls, channel, data, phrase):
        item = super().__new__(cls, (channel, data))
        item.phrase = phrase
        return item


class LiveProcessor:
    dropped=0
    full_since=None
    stall_seconds=STALL_SECONDS
    microphone_muted=False
    microphone_cutoff=0.0
    def __init__(self,config,allow_cloud,routes,threshold=350,show_captions=False,json_events=False,silence_ms=SILENCE_FRAMES*20,stream_captions=False,stream_interval_ms=1000,max_segment_ms=None):
        if len(routes)!=2:raise ValueError("Two routes required")
        if not 200<=stream_interval_ms<=5000:raise ValueError("Stream interval must be 200–5000 ms")
        if max_segment_ms is None:max_segment_ms=MAX_SEGMENT_FRAMES*20
        if not isinstance(max_segment_ms,int) or not 160<=max_segment_ms<=8000:
            raise ValueError("Max segment length must be 160–8000 ms")
        self.routes=routes
        max_frames=max(1,max_segment_ms//20)
        try:profile=load_config(config)[0]
        except (OSError,ValueError,ProviderError):profile={}  # the worker reports the broken profile
        mode=profile.get("vad","auto")
        try:detectors,self.vad=load_detectors(mode)
        except (ValueError,RuntimeError) as exc:raise ProviderError(str(exc)) from None
        # Each channel has its own spoken language, so possibly its own recogniser.
        self.segmenters=[Segmenter(threshold,silence_ms,max_frames,detector,cuts_at_pause(profile,route.source))
                         for route,detector in zip(routes,detectors)]
        self.stream_captions=stream_captions
        # Partials only make sense where a route transcribes (not original/mute).
        self.streams=[r.mode not in ("original","mute") for r in routes]
        self.acc=[bytearray(),bytearray()]
        self.next_partial=[time.monotonic(),time.monotonic()]
        self.partial_text=["",""]
        self.partial_interval=stream_interval_ms/1000
        self.show_captions=show_captions
        self.json_events=json_events
        self.levels=[0,0]
        self.last_levels=time.monotonic()
        ctx=mp.get_context("spawn")
        self.requests=ctx.Queue(MAX_QUEUE)
        self.results=ctx.Queue(MAX_QUEUE)
        self.process=ctx.Process(target=worker,args=(str(config),allow_cloud,routes,self.requests,self.results),daemon=True)
        self.closed=False
        # Whether the loaded TTS actually streams (declared by the worker).
        self.audio_streaming=False
        # A request can start just before a phrase expires.
        if allow_cloud:self.stall_seconds+=CLOUD_TIMEOUT
        if self.json_events:
            print("VB_EVENT "+json.dumps({"type":"diagnostic","code":"engine_loading"}),flush=True)
        self.process.start()
        try:
            deadline=time.monotonic()+120
            while True:
                try:msg=self.results.get(timeout=.25)
                except queue.Empty:
                    if not self.process.is_alive() or time.monotonic()>deadline:
                        raise ProviderError("Inference worker did not initialize")
                    continue
                if msg[0]!="ready":
                    kind=str(msg[1])[:60] if msg[0]=="error" and len(msg)>1 and isinstance(msg[1],str) else "unexpected"
                    detail=msg[2] if msg[0]=="error" and len(msg)>2 and isinstance(msg[2],str) else ""
                    raise ProviderError("Inference worker initialization failed ("+kind+")"+(": "+detail if detail else "; see the engine log"))
                # A remote preview competes with the final ASR request on
                # the same serial worker, often taking longer than its interval.
                if len(msg)>1 and msg[1]:self.stream_captions=False
                self.audio_streaming=bool(len(msg)>2 and msg[2])
                self.route_info=msg[3] if len(msg)>3 and isinstance(msg[3],dict) else {}
                if self.json_events:
                    event={"type":"diagnostic","code":"engine_ready",
                           "audio_streaming":self.audio_streaming,"vad":self.vad}
                    if self.route_info:event["route"]=self.route_info
                    print("VB_EVENT "+json.dumps(event),flush=True)
                break
        except BaseException:
            self.close()
            raise
    def set_microphone_muted(self, muted):
        self.microphone_muted=muted
        # Both edges invalidate in-flight results, including late TTS chunks
        # arriving after unmute. The incoming route is never reset.
        self.microphone_cutoff=time.monotonic()
        segmenter=self.segmenters[0]
        self.segmenters[0]=Segmenter(segmenter.threshold,segmenter.silence_frames*20,segmenter.max_frames,
                                     segmenter.detector,segmenter.cut_at_pause)
        self.acc[0].clear()
        self.partial_text[0]=""
        self.levels[0]=0
        self.next_partial[0]=self.microphone_cutoff

    def accept(self,ch,frame):
        if ch==0 and self.microphone_muted:return b""
        route=self.routes[ch]
        if self.json_events:
            self.levels[ch]=max(self.levels[ch],max(abs(s) for s in struct.unpack("<320h",frame)))
        if route.mode not in ("mute","original"):
            segment=self.segmenters[ch].feed(frame)
            if segment:
                now=time.monotonic()
                self.acc[ch].clear()
                if self.stream_captions and self.streams[ch]:
                    # A cut phrase leaves its last words in the segmenter.
                    self.acc[ch].extend(b"".join(getattr(self.segmenters[ch],"data",())))
                self.next_partial[ch]=now
                try:
                    tail_ms=getattr(self.segmenters[ch],"tail_ms",0)
                    self.requests.put_nowait(("segment",ch,now,segment,tail_ms))
                    self.full_since=None
                except queue.Full:
                    if self.full_since is None:self.full_since=now
                    if now-self.full_since>self.stall_seconds:
                        # The worker lags behind the speech (slow CPU
                        # synthesis or heavy models): drop the oldest queued
                        # phrase so a slow engine degrades into skipped
                        # captions instead of dropping the call.
                        try:self.requests.get_nowait()
                        except queue.Empty:pass
                        self.full_since=now
                    self.dropped+=1
                    if self.json_events:
                        print("VB_EVENT "+json.dumps({"type":"dropped","channel":ch,"total":self.dropped}),flush=True)
                    elif self.show_captions:
                        print("[skipped] phrase dropped: speech backlog",flush=True)
            elif self.stream_captions and self.streams[ch] and self.segmenters[ch].data:
                # Mirror only a phrase actually in progress: the segmenter's
                # silent pre-buffer must never reach the worker (recognition
                # models hallucinate speech on near-silence), and the
                # accumulator stays empty during quiet so partials restart
                # with the phrase. Bounded by the segmenter's own frame cap.
                self.acc[ch].extend(frame)
                now=time.monotonic()
                if now-self.next_partial[ch]>=self.partial_interval:
                    try:headroom=self.requests.qsize()<MAX_QUEUE-PARTIAL_HEADROOM
                    except NotImplementedError:headroom=False
                    if headroom:
                        self.next_partial[ch]=now
                        try:self.requests.put_nowait(("partial",ch,now,bytes(self.acc[ch])))
                        except queue.Full:pass  # best effort, never fatal
        # A processed route must NEVER emit the unmodified original.
        return frame if route.mode in ("original","captions") else b""
    def drain(self):
        now=time.monotonic()
        if self.json_events and now-self.last_levels>=0.5:
            print("VB_EVENT "+json.dumps({"type":"levels","peaks":self.levels}),flush=True)
            self.levels=[0,0]
            self.last_levels=now
        while True:
            try:msg=self.results.get_nowait()
            except queue.Empty:break
            kind=msg[0]
            self.full_since=None
            if kind=="error":
                # The worker already sends the exception type and a curated
                # detail (see safe_detail); surface them instead of dropping them.
                etype=str(msg[1])[:60] if len(msg)>1 and isinstance(msg[1],str) else "unknown"
                detail=msg[2] if len(msg)>2 and isinstance(msg[2],str) else ""
                raise ProviderError("Inference worker failed ("+etype+")"+(": "+detail if detail else "")+"; session stopped")
            if (len(msg)>2 and msg[1]==0 and
                    (self.microphone_muted or msg[2]<=self.microphone_cutoff)):
                continue
            if kind in ("text","chunk","done") and time.monotonic()-msg[2]>MAX_AGE:
                # Only report once, on the terminal event for this phrase.
                if kind!="done":continue
                kind="canceled"
                msg=(kind,msg[1],msg[2],round((time.monotonic()-msg[2])*1000+msg[3].get("endpoint_ms",0),1))
            if kind=="text":
                _,ch,created,original,translation,timing=msg
                self.partial_text[ch]=""  # the final caption supersedes any partial
                if original and self.show_captions:
                    if self.json_events:
                        print("VB_EVENT "+json.dumps({"type":"caption","channel":ch,"original":safe_text(original),"translated":safe_text(translation),"latency_ms":round((time.monotonic()-created)*1000+timing.get("endpoint_ms",0))},ensure_ascii=False),flush=True)
                    else:
                        print(f"[{'YOU' if ch==0 else 'THEM'}] {safe_text(original)}",flush=True)
                        if translation!=original:print(f"  → {safe_text(translation)}",flush=True)
            elif kind=="partial":
                _,ch,created,text=msg
                # Best effort like the worker side: stale partials drop silently.
                if time.monotonic()-created>MAX_AGE:continue
                if text==self.partial_text[ch]:continue
                self.partial_text[ch]=text
                if self.json_events:
                    print("VB_EVENT "+json.dumps({"type":"caption_partial","channel":ch,"text":safe_text(text),"latency_ms":round((time.monotonic()-created)*1000)},ensure_ascii=False),flush=True)
                elif self.show_captions:
                    print(f"[{'YOU' if ch==0 else 'THEM'}~] {safe_text(text)}",flush=True)
            elif kind=="chunk":
                _,ch,created,data=msg
                yield AudioChunk(ch,data,("phrase",ch,created))
            elif kind in ("canceled","unavailable"):
                ch=msg[1]
                self.partial_text[ch]=""
                if self.json_events:
                    event={"type":kind,"channel":ch}
                    if kind=="canceled":event["latency_ms"]=msg[3]
                    print("VB_EVENT "+json.dumps(event),flush=True)
                elif self.show_captions:
                    print("[skipped] "+kind,flush=True)
            elif kind=="done":
                _,ch,created,metrics=msg
                if self.json_events:
                    print("VB_EVENT "+json.dumps({"type":"metrics","channel":ch,"latency_ms":round((time.monotonic()-created)*1000+metrics.get("endpoint_ms",0)),**metrics}),flush=True)
            else:raise ProviderError("Unexpected inference event")
        if not self.process.is_alive():raise ProviderError("Inference worker exited")
    def close(self):
        if self.closed:return
        self.closed=True
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(3)
            if self.process.is_alive():self.process.kill();self.process.join(3)
        self.requests.cancel_join_thread();self.results.cancel_join_thread()
        self.requests.close();self.results.close()
