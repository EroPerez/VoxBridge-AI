"""VoxBridge offline file/text commands and Linux live interpreter."""
import argparse
import json
from pathlib import Path
import sys
from .providers import (ProviderError,load_providers,decode_audio,wav_bytes,hex_transcribe)
from .pipeline import Route,process

def write_new(path,data):
    # Prevent silent replacement of an existing document/audio.
    with open(path,"xb") as f:f.write(data)

def main(argv=None):
    cli=argparse.ArgumentParser(prog="voxbridge",description=__doc__)
    sub=cli.add_subparsers(dest="action",required=True)
    for name in ("speak","translate","process"):
        p=sub.add_parser(name);p.add_argument("--config",required=True);p.add_argument("--allow-cloud",action="store_true")
        if name in ("speak","translate"):p.add_argument("--text",required=True)
        if name in ("translate","process"):p.add_argument("--source",choices=("en","es"),required=True)
        p.add_argument("--target",choices=("en","es"),required=True)
        if name in ("speak","process"):p.add_argument("--output",required=True)
        if name=="process":p.add_argument("--input",required=True)
    p=sub.add_parser("hex-import");p.add_argument("input")
    args=cli.parse_args(argv)
    try:
        if args.action=="hex-import":print(hex_transcribe(args.input));return 0
        if args.action=="speak":
            p=load_providers(args.config,args.allow_cloud,("tts",))
            write_new(args.output,wav_bytes(p.tts.speak(args.text,args.target)))
        elif args.action=="translate":
            p=load_providers(args.config,args.allow_cloud,("translator",))
            print(p.translator.translate(args.text,args.source,args.target))
        else:
            p=load_providers(args.config,args.allow_cloud)
            src=Path(args.input)
            if not src.is_file() or src.stat().st_size>64*1024*1024:raise ProviderError("Invalid input file")
            pcm=decode_audio(src.read_bytes())
            text,translated,audio=process(p,pcm,Route(args.source,args.target,
                                   "normalize" if args.source==args.target else "translate"))
            if not audio:raise ProviderError("No speech detected")
            write_new(args.output,wav_bytes(audio))
            print(json.dumps({"original":text,"translated":translated},ensure_ascii=False))
        return 0
    except (ProviderError,ValueError,OSError,KeyError,ImportError,RuntimeError,TimeoutError) as exc:
        # CLI failures show configuration guidance, not raw audio or remote exception bodies.
        msg=str(exc) if isinstance(exc,ProviderError) else type(exc).__name__
        print("VoxBridge:",msg,file=sys.stderr);return 1
if __name__=="__main__":sys.exit(main())
