"""Install a source release into a repo-local isolated Python environment."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import venv

ROOT=Path(__file__).resolve().parents[1]

def run(*cmd):
    print("+",*map(str,cmd),flush=True)
    subprocess.run(list(map(str,cmd)),cwd=ROOT,check=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models",action="store_true",help="Explicitly download the local model bundle")
    parser.add_argument("--pronunciation",action="store_true",help="Install optional phoneme ONNX runtime")
    parser.add_argument("--voice-vault",action="store_true",help="Install optional encryption and native keyring")
    parser.add_argument("--cloud",action="store_true",help="Install optional cloud provider dependency")
    parser.add_argument("--no-dependencies",action="store_true",help="Only build native adapter and create launcher; no pip downloads")
    args=parser.parse_args()
    if not (sys.platform.startswith("linux") or sys.platform in ("win32","darwin")):
        parser.error("Supported desktop systems: Linux, Windows, macOS")
    if not (3,11)<=sys.version_info[:2]<=(3,12):
        parser.error("Use Python 3.11 or 3.12 for the model stack")
    if not shutil.which("ffmpeg"):
        parser.error("Install FFmpeg first and ensure it is on PATH")
    linux=sys.platform.startswith("linux")
    windows=sys.platform=="win32"
    if linux:
        for tool in ("make","c++","pactl","parec","pacat"):
            if not shutil.which(tool):parser.error("Install required tool: "+tool)
    if windows and not shutil.which("cl.exe"):
        parser.error("Run from Visual Studio Developer PowerShell (C++ workload/SDK)")
    if args.no_dependencies and (args.models or args.pronunciation or args.voice_vault or args.cloud):
        parser.error("Optional installation requires dependencies")
    environment=ROOT/".venv"
    venv.EnvBuilder(with_pip=not args.no_dependencies).create(environment)
    interpreter=environment/("Scripts/python.exe" if windows else "bin/python")
    if not args.no_dependencies:
        req=["requirements-local.txt"]
        if sys.platform=="darwin":req.append("requirements-macos.txt")
        if args.models:req.append("requirements-model-install.txt")
        if args.pronunciation:req.append("requirements-pronunciation.txt")
        if args.voice_vault:req.append("requirements-voice-vault.txt")
        if args.cloud:req.append("requirements-cloud.txt")
        run(interpreter,"-m","pip","install",*[item for f in req for item in ("-r",f)])
        run(interpreter,"-m","pip","check")
    if linux:run("make","shared","test","pcm-router-test")
    if windows:run("powershell.exe","-NoProfile","-File",ROOT/"adapters/windows/build.ps1","-Test")
    if args.models:
        if not (ROOT/"models").exists():run(interpreter,"scripts/install_models.py","--download")
        run(interpreter,"scripts/install_models.py","--verify")
        run(interpreter,"scripts/model_smoke.py")
    run(interpreter,"-m","voxbridge.studio","--help")
    if windows:
        launcher=ROOT/"VoxBridge.cmd"
        launcher.write_text('@echo off\ncd /d "%~dp0"\n"%~dp0.venv\\Scripts\\python.exe" -m voxbridge.studio\n',encoding="utf-8")
    else:
        launcher=ROOT/"VoxBridge.sh"
        launcher.write_text('#!/bin/sh\ncd -- "$(dirname -- "$0")" || exit 1\nexec ./.venv/bin/python -m voxbridge.studio "$@"\n',encoding="utf-8")
        launcher.chmod(0o700)
    print("Installed launcher:",launcher)
    if not args.models:print("Models not installed by this command; configure an existing local bundle or run with --models.")
    return 0
if __name__=="__main__":
    try:sys.exit(main())
    except (OSError,subprocess.CalledProcessError) as exc:print("Installation failed:",exc,file=sys.stderr);sys.exit(1)
