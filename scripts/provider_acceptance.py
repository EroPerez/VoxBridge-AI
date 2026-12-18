"""Run real provider acceptance checks on synthetic non-personal phrases."""
import argparse
import json
from pathlib import Path
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from voxbridge.providers import load_config,load_providers
from voxbridge.pipeline import Route,process

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config",default="configs/installed.example.json")
    parser.add_argument("--fixture-config",default="configs/installed.example.json",help="Local TTS fixture profile; never uses clone or hybrid")
    parser.add_argument("--allow-cloud",action="store_true",help="Authorize real cloud API requests with synthetic speech/text; charges may apply")
    parser.add_argument("--confirm-authorized-voice",action="store_true")
    args=parser.parse_args()
    try:
        cfg,_=load_config(args.config)
        fixture,_=load_config(args.fixture_config)
        if fixture.get("profile","local")!="local" or fixture.get("tts",{}).get("provider")=="xtts":
            raise ValueError("Fixture must be a non-cloned local voice")
        if cfg.get("profile")=="hybrid" and not args.allow_cloud:raise ValueError("Cloud authorization required")
        if cfg.get("tts",{}).get("provider")=="xtts" and not args.confirm_authorized_voice:raise ValueError("Authorized voice consent required")
        synthesis=load_providers(args.fixture_config,False,("tts",)).tts
        providers=load_providers(args.config,args.allow_cloud)
        report=[]
        for source,target,text in [("en","es","I have no blockers today."),("es","en","Hoy no tengo bloqueos.")]:
            signal=synthesis.speak(text,source)
            metrics={}
            start=time.monotonic()
            original,translated,audio=process(providers,signal,Route(source,target,"translate"),metrics)
            if not original.strip() or not translated.strip() or not audio:raise RuntimeError("Empty provider output")
            report.append({"direction":source+"-"+target,"output_ms":len(audio)/32,
                           "pipeline_ms":round((time.monotonic()-start)*1000,1),**metrics})
        print(json.dumps({"result":"passed","profile":cfg.get("profile","local"),"directions":report,
                          "note":"Real provider execution with synthetic inputs; does not establish semantic quality, voice identity or hardware latency."},indent=2))
        return 0
    except Exception as exc:
        print("Provider acceptance failed:",type(exc).__name__,file=sys.stderr);return 1
if __name__=="__main__":sys.exit(main())
