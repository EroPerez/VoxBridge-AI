"""Bounded subprocess worker for live phrase interpretation."""
import multiprocessing as mp
import json
import queue
import re
import struct
import time
from .pipeline import Route,Segmenter,process_stream,SILENCE_FRAMES
from .providers import load_providers,ProviderError

MAX_AGE=20
MAX_QUEUE=4

def safe_detail(exc,limit=160):
    """Curated ProviderError text only; other exception types never leak their message."""
    if not isinstance(exc,ProviderError):return ""
    text=re.sub(r"(?:[A-Za-z]:)?[\\/][^\s:;,)\"']+","<ruta>",str(exc))
    return " ".join(text.split())[:limit]

def worker(config,cloud,routes,requests,results,max_age=MAX_AGE):
    try:
        needs=set()
        for r in routes:
            if r.mode not in ("original","mute"):
                needs.add("asr")
                if r.source!=r.target:needs.add("translator")
                if r.mode in ("translate","normalize"):needs.add("tts")
        p=load_providers(config,cloud,needs)
        results.put(("ready",),timeout=2)
        while True:
            job=requests.get()
            if job is None:break
            ch,created,pcm=job
            if time.monotonic()-created>max_age:raise ProviderError("Speech backlog exceeded deadline")
            metrics={"queue_ms":round((time.monotonic()-created)*1000,1),"input_ms":round(len(pcm)/32,1)}
            total=0
            canceled=False
            for original,translation,chunk in process_stream(p,pcm,routes[ch],metrics):
                if time.monotonic()-created>max_age:
                    # Closing the generator stops in-flight synthesis mid-phrase.
                    canceled=True
                    break
                if chunk is None:
                    # Text travels ahead of audio so captions render during synthesis.
                    results.put(("text",ch,created,original,translation,dict(metrics)),timeout=2)
                elif chunk:
                    total+=len(chunk)
                    results.put(("chunk",ch,created,chunk),timeout=2)
            if canceled or time.monotonic()-created>max_age:
                # Stale phrases are canceled instead of killing the session;
                # newer speech keeps flowing and nothing stale can play out.
                results.put(("canceled",ch,created,round((time.monotonic()-created)*1000,1)),timeout=2)
                continue
            metrics["output_ms"]=round(total/32,1)
            results.put(("done",ch,created,dict(metrics)),timeout=2)
    except Exception as exc:
        # Never put raw audio or provider exception text into diagnostics.
        try:results.put(("error",type(exc).__name__,safe_detail(exc)),timeout=1)
        except queue.Full:pass

class LiveProcessor:
    def __init__(self,config,allow_cloud,routes,threshold=350,show_captions=False,json_events=False,silence_ms=SILENCE_FRAMES*20):
        if len(routes)!=2:raise ValueError("Two routes required")
        self.routes=routes
        self.segmenters=[Segmenter(threshold,silence_ms),Segmenter(threshold,silence_ms)]
        self.show_captions=show_captions
        self.json_events=json_events
        self.levels=[0,0]
        self.last_levels=time.monotonic()
        ctx=mp.get_context("spawn")
        self.requests=ctx.Queue(MAX_QUEUE)
        self.results=ctx.Queue(MAX_QUEUE)
        self.process=ctx.Process(target=worker,args=(str(config),allow_cloud,routes,self.requests,self.results),daemon=True)
        self.closed=False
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
                if self.json_events:
                    print("VB_EVENT "+json.dumps({"type":"diagnostic","code":"engine_ready"}),flush=True)
                break
        except BaseException:
            self.close()
            raise
    def accept(self,ch,frame):
        route=self.routes[ch]
        if self.json_events:
            self.levels[ch]=max(self.levels[ch],max(abs(s) for s in struct.unpack("<320h",frame)))
        if route.mode not in ("mute","original"):
            segment=self.segmenters[ch].feed(frame)
            if segment:
                try:self.requests.put_nowait((ch,time.monotonic(),segment))
                except queue.Full:raise ProviderError("Speech queue full; session stopped") from None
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
            if kind=="error":raise ProviderError("Inference worker failed; session stopped")
            if kind=="text":
                _,ch,created,original,translation,_metrics=msg
                if time.monotonic()-created>MAX_AGE:raise ProviderError("Stale speech result discarded; session stopped")
                if original and self.show_captions:
                    # Strip terminal control characters from untrusted ASR and translation.
                    safe=lambda s:"".join(c for c in s if c.isprintable() or c==" ")
                    if self.json_events:
                        print("VB_EVENT "+json.dumps({"type":"caption","channel":ch,"original":safe(original),"translated":safe(translation),"latency_ms":round((time.monotonic()-created)*1000)},ensure_ascii=False),flush=True)
                    else:
                        print(f"[{'YOU' if ch==0 else 'THEM'}] {safe(original)}",flush=True)
                        if translation!=original:print(f"  → {safe(translation)}",flush=True)
            elif kind=="chunk":
                _,ch,created,data=msg
                if time.monotonic()-created>MAX_AGE:raise ProviderError("Stale speech result discarded; session stopped")
                yield ch,data
            elif kind=="canceled":
                _,ch,created,latency=msg
                if self.json_events:
                    print("VB_EVENT "+json.dumps({"type":"canceled","channel":ch,"latency_ms":latency}),flush=True)
            elif kind=="done":
                _,ch,created,metrics=msg
                if self.json_events:
                    print("VB_EVENT "+json.dumps({"type":"metrics","channel":ch,"latency_ms":round((time.monotonic()-created)*1000),**metrics}),flush=True)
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
