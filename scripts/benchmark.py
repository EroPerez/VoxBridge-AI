"""Measure actual local stages on non-personal, synthetic test phrases."""
import argparse
import json
from pathlib import Path
import platform
import re
import statistics
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from voxbridge.providers import load_providers,load_config
from voxbridge.pipeline import process,Route

CASES=[
    ("en","es","I have no blockers today.","Hoy no tengo bloqueos."),
    ("en","es","Please review pull request 42.","Por favor revisa la solicitud de incorporación 42."),
    ("es","en","La reunión comienza a las nueve.","The meeting starts at nine."),
    ("es","en","Tenemos 3 tareas pendientes.","We have 3 pending tasks."),
]

def tokens(text):return re.findall(r"\w+",text.casefold(),re.UNICODE)

def wer(expected,actual):
    a,b=tokens(expected),tokens(actual)
    if not a:raise ValueError("Reference text is empty")
    prev=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        curr=[i]
        for j,y in enumerate(b,1):curr.append(min(prev[j]+1,curr[-1]+1,prev[j-1]+(x!=y)))
        prev=curr
    return round(prev[-1]/len(a),3)

def percentile(values,p):
    ordered=sorted(values)
    index=(len(ordered)-1)*p
    low=int(index);high=min(low+1,len(ordered)-1)
    return round(ordered[low]+(ordered[high]-ordered[low])*(index-low),1)

def run(config,tts_only=False,repeats=3):
    cfg,_=load_config(config)
    if cfg.get("profile","local")!="local":raise ValueError("Benchmark requires a local profile")
    start=time.perf_counter()
    p=load_providers(config,False,("tts",) if tts_only else ("tts","asr","translator"))
    load_ms=round((time.perf_counter()-start)*1000,1)
    rows=[]
    for _ in range(repeats):
        for source,target,text,reference in CASES[:2] if tts_only else CASES:
            start=time.perf_counter()
            pcm=p.tts.speak(text,source)
            tts_ms=round((time.perf_counter()-start)*1000,1)
            if not pcm:raise RuntimeError("Empty fixture synthesis")
            metrics={"fixture_tts_ms":tts_ms,"fixture_audio_ms":round(len(pcm)/32,1)}
            if not tts_only:
                started=time.perf_counter()
                recognized,translation,audio=process(p,pcm,Route(source,target,"translate"),metrics)
                if not recognized or not translation or not audio:raise RuntimeError("Empty model result")
                metrics.update(end_to_end_ms=round((time.perf_counter()-started)*1000,1),
                               asr_wer=wer(text,recognized),translation_reference_wer=wer(reference,translation),
                               numbers_preserved=re.findall(r"\d+",text)==re.findall(r"\d+",translation),
                               synthesized_audio_ms=round(len(audio)/32,1))
            rows.append({"direction":source if tts_only else source+"-"+target,**metrics})
    key="fixture_tts_ms" if tts_only else "end_to_end_ms"
    values=[row[key] for row in rows]
    return {"platform":platform.platform(),"processor":platform.processor(),"mode":"tts-only" if tts_only else "full",
            "model_load_ms":load_ms,"samples":rows,"latency_ms":{"median":round(statistics.median(values),1),
            "p95":percentile(values,.95),"max":max(values)},
            "note":"Synthetic audio; not call-device latency. Translation reference WER is a lexical proxy, not semantic quality. Digit check does not recognize spelled-out numbers."}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config",default="configs/installed.example.json")
    parser.add_argument("--tts-only",action="store_true")
    parser.add_argument("--repeats",type=int,default=3)
    args=parser.parse_args()
    if not 1<=args.repeats<=20:parser.error("repeats must be 1–20")
    try:print(json.dumps(run(args.config,args.tts_only,args.repeats),indent=2));return 0
    except Exception as exc:print("Benchmark:",str(exc),file=sys.stderr);return 1
if __name__=="__main__":sys.exit(main())
