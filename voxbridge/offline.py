"""Linux network namespace launcher for local-only CLI or live audio.
Blocks network egress only: the caller's filesystem, devices and local Unix
sockets remain accessible. This is not a filesystem or device sandbox.
Fails closed if Bubblewrap/namespace support is unavailable.
"""
import argparse
import os
from pathlib import Path
import shutil
import sys
from .providers import load_config,ProviderError

from .runtime import command as child_command, data_root

ROOT=data_root()
def isolate(child):
    if not sys.platform.startswith("linux"):
        raise ProviderError("Strict offline launcher requires Linux")
    bwrap=shutil.which("bwrap")
    if not bwrap:raise ProviderError("Install bubblewrap; no unisolated fallback")
    return [bwrap,"--unshare-net","--die-with-parent","--bind","/","/","--proc","/proc",
            "--chdir",str(ROOT),"--",*child]

def command(config,action,args):
    if not sys.platform.startswith("linux"):
        raise ProviderError("Strict offline launcher requires Linux")
    cfg,_=load_config(config)
    if cfg.get("profile","local")!="local":
        raise ProviderError("Strict offline mode requires a local profile")
    if cfg.get("asr",{}).get("provider")=="hex":
        raise ProviderError("Hex localhost is outside the isolated network namespace; use in-process ASR")
    if cfg.get("tts",{}).get("provider")=="remote" or "s2st" in cfg:
        raise ProviderError("A speech server is outside the isolated network namespace; use an in-process voice")
    if any(v=="--allow-cloud" or v.startswith("--allow-cloud=") or v=="--config" or v.startswith("--config=") for v in args):
        raise ProviderError("Cloud access and overriding configuration are forbidden")
    if action not in ("speak","translate","process","live"):
        raise ProviderError("Unsupported strict offline operation")
    child=(child_command("adapters.linux.bridge","start") if action=="live"
           else child_command("voxbridge",action))
    # Network only: retain caller's existing filesystem rights and local Unix sound socket.
    return isolate([*child,"--config",str(Path(config).resolve()),*args])

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config",required=True)
    parser.add_argument("action",choices=("speak","translate","process","live"))
    parser.add_argument("args",nargs=argparse.REMAINDER)
    a=parser.parse_args()
    args=a.args[1:] if a.args and a.args[0]=="--" else a.args
    try:
        # Exec the sandbox itself: if setup fails it returns nonzero, never runs outside it.
        cmd=command(a.config,a.action,args)
        os.execv(cmd[0],cmd)
    except (ProviderError,OSError,ValueError) as exc:
        print("Strict offline:",exc,file=sys.stderr);return 1
if __name__=="__main__":sys.exit(main())
