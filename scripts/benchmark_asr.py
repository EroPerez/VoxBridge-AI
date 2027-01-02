"""Compare speech recognisers on your own recordings, cut the way live mode cuts them.

The TSV has one recording per line: path to a 16 kHz mono PCM16 WAV (relative to
the TSV) and its reference text. Each engine is ``name=provider:model_dir``, for
example ``base=whisper:models/whisper-base`` or
``parakeet=parakeet:models/parakeet-v3``.
"""
import argparse
import json
from pathlib import Path
import platform
import re
import sys
import time
import wave
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
from benchmark import percentile
from voxbridge.pipeline import Segmenter,FRAME
from voxbridge.providers import Parakeet,Whisper,cuts_at_pause
from voxbridge.vad import load_detectors

ENGINES={"whisper":Whisper,"parakeet":Parakeet}


def words(text):return re.findall(r"\w+",text.casefold(),re.UNICODE)


def errors(reference,heard):
    """Word edit distance."""
    previous=list(range(len(heard)+1))
    for i,expected in enumerate(reference,1):
        current=[i]
        for j,actual in enumerate(heard,1):
            current.append(min(previous[j]+1,current[-1]+1,previous[j-1]+(expected!=actual)))
        previous=current
    return previous[-1]


def read_pcm(path):
    with wave.open(str(path)) as audio:
        if (audio.getnchannels(),audio.getsampwidth(),audio.getframerate())!=(1,2,16000):
            raise SystemExit(f"{path}: expected 16 kHz mono PCM16")
        return audio.readframes(audio.getnframes())


def phrases(pcm,segmenter):
    pcm+=bytes(16000*2)  # a final pause closes the last phrase
    found=[segmenter.feed(pcm[i:i+FRAME]) for i in range(0,len(pcm)-FRAME+1,FRAME)]
    return [phrase for phrase in [*found,segmenter.flush()] if phrase]


def main():
    parser=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tsv",type=Path)
    parser.add_argument("--language",required=True,choices=("es","en"))
    parser.add_argument("--engine",action="append",required=True,metavar="name=provider:model_dir")
    parser.add_argument("--whole",action="store_true",help="also transcribe each recording uncut")
    args=parser.parse_args()
    detector=load_detectors("auto",1)[0][0]
    corpus=[]
    for line in args.tsv.read_text(encoding="utf-8").splitlines():
        if not line.strip():continue
        name,reference=line.split("\t",1)
        pcm=read_pcm(args.tsv.parent/name)
        corpus.append((words(reference),pcm))
    total=sum(len(reference) for reference,_ in corpus)
    if not total:raise SystemExit("No reference words")
    report={"machine":platform.machine(),"language":args.language,"recordings":len(corpus),
            "audio_s":round(sum(len(pcm) for _,pcm in corpus)/32000),"engines":{}}
    for spec in args.engine:
        name,rest=spec.split("=",1)
        provider,model=rest.split(":",1)
        before=time.perf_counter()
        asr=ENGINES[provider]({"model":str(Path(model).resolve())},Path.cwd())
        loaded=time.perf_counter()-before
        asr.transcribe(bytes(32000),args.language)  # warm-up, not measured
        times,wrong,spoken,kept,count=[],0,0.0,0,0
        for reference,pcm in corpus:
            # Each recogniser gets the phrases live mode would give it.
            if detector is not None:detector.reset()
            cut=phrases(pcm,Segmenter(detector=detector,cut_at_pause=cuts_at_pause({"asr":{"provider":provider}})))
            count+=len(cut);kept+=sum(map(len,cut))
            heard=[]
            for phrase in cut:
                before=time.perf_counter()
                heard.append(asr.transcribe(phrase,args.language))
                times.append((time.perf_counter()-before)*1000)
                spoken+=len(phrase)/32000
            wrong+=errors(reference,words(" ".join(heard)))
        result={"load_s":round(loaded,1),"wer":round(wrong/total,3),"phrases":count,
                # Well below 0.7 usually means the recordings are too quiet for the volume threshold.
                "audio_in_phrases":round(kept/sum(len(pcm) for _,pcm in corpus),2),
                "p50_ms":percentile(times,.5),"p95_ms":percentile(times,.95),
                "real_time_factor":round(sum(times)/1000/spoken,3)}
        if args.whole:
            result["wer_uncut"]=round(sum(errors(reference,words(asr.transcribe(pcm,args.language)))
                                          for reference,pcm in corpus)/total,3)
        report["engines"][name]=result
        print(name,json.dumps(result),file=sys.stderr,flush=True)
        del asr
    print(json.dumps(report,indent=2))


if __name__=="__main__":
    main()
