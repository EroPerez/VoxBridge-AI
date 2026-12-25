"""Install a source release into a repo-local isolated Python environment."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import venv

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from voxbridge.python_compat import MESSAGE, supported

def prepare_environment(environment, with_pip):
    """Never reuse an incompatible venv or silently overwrite its packages."""
    interpreter=environment/("Scripts/python.exe" if sys.platform=="win32" else "bin/python")
    if environment.is_symlink():
        raise RuntimeError("Refusing a symlinked .venv")
    if environment.exists():
        try:
            actual=subprocess.check_output([str(interpreter),"-c",
                "import sys; print(sys.implementation.name, *sys.version_info[:2])"],text=True,stderr=subprocess.DEVNULL).strip()
        except (OSError,RuntimeError,subprocess.CalledProcessError):
            actual="broken"
        expected=f"cpython {sys.version_info.major} {sys.version_info.minor}"
        if actual!=expected:
            raise RuntimeError(f"Existing .venv is {actual}; expected {expected}. Close VoxBridge, rename .venv (e.g. .venv-old), and rerun. Models and configs are not stored in .venv.")
    # A venv made with --copies reports the distribution's default python as its base,
    # which can be another version, so call the matching base interpreter by name.
    base=Path(sys.base_prefix)/"bin"/f"python{sys.version_info.major}.{sys.version_info.minor}"
    if sys.platform!="win32" and sys.prefix!=sys.base_prefix and base.exists():
        subprocess.run([str(base),"-m","venv","--copies",*([] if with_pip else ["--without-pip"]),str(environment)],check=True)
    else:
        venv.EnvBuilder(with_pip=with_pip).create(environment)
    return interpreter

def run(*cmd):
    print("+",*map(str,cmd),flush=True)
    subprocess.run(list(map(str,cmd)),cwd=ROOT,check=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models",action="store_true",help="Explicitly download the local model bundle")
    parser.add_argument("--pronunciation",action="store_true",help="Install optional phoneme ONNX runtime")
    parser.add_argument("--voice-vault",action="store_true",help="Install optional encryption and native keyring")
    parser.add_argument("--clone",action="store_true",help="Install optional local voice cloning engine (NeuTTS Mini 1)")
    parser.add_argument("--signaling",action="store_true",help="Install optional mobile WebRTC signaling dependency")
    parser.add_argument("--cloud",action="store_true",help="Install optional cloud provider dependency")
    parser.add_argument("--no-dependencies",action="store_true",help="Only build native adapter and create launcher; no pip downloads")
    args=parser.parse_args()
    if not (sys.platform.startswith("linux") or sys.platform in ("win32","darwin")):
        parser.error("Supported desktop systems: Linux, Windows, macOS")
    if not supported():
        parser.error(MESSAGE)
    if not shutil.which("ffmpeg"):
        parser.error("Install FFmpeg first and ensure it is on PATH")
    linux=sys.platform.startswith("linux")
    windows=sys.platform=="win32"
    if linux:
        for tool in ("make","c++","pactl","parec","pacat"):
            if not shutil.which(tool):parser.error("Install required tool: "+tool)
    if windows and not shutil.which("cl.exe"):
        parser.error("Run from Visual Studio Developer PowerShell (C++ workload/SDK)")
    if args.no_dependencies and (args.models or args.pronunciation or args.voice_vault or args.clone or args.cloud or args.signaling):
        parser.error("Optional installation requires dependencies")
    environment=ROOT/".venv"
    interpreter=prepare_environment(environment,not args.no_dependencies)
    if not args.no_dependencies:
        req=["locks/local.txt"]
        if sys.platform=="darwin":req.append("locks/macos.txt")
        if args.models:req.append("locks/model-install.txt")
        if args.pronunciation:req.append("locks/pronunciation.txt")
        if args.voice_vault:req.append("locks/voice-vault.txt")
        if args.clone:req.append("locks/clone.txt")
        if args.cloud:req.append("locks/cloud.txt")
        if args.signaling:req.append("locks/signaling.txt")
        run(interpreter,"-m","pip","install","--require-hashes",*[item for f in req for item in ("-r",f)])
        run(interpreter,"-m","pip","check")
        run(interpreter,"scripts/check_model_stack.py")
        if args.clone:
            run(interpreter,"scripts/install_clone.py","--check")
    if linux:run("make","shared","test","pcm-router-test")
    if sys.platform=="darwin":run("make","test","pcm-router-test")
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
    if args.no_dependencies:
        print("Build only: dependencies not installed, readiness check skipped.")
        return 0
    # Final readiness gate: every required piece, with exact fixes on failure.
    doctor = subprocess.run([str(interpreter), str(ROOT / "scripts/check_install.py")],
                            cwd=ROOT, check=False)
    if doctor.returncode:
        return doctor.returncode
    if not args.models:print("Models not installed by this command; configure an existing local bundle or run with --models.")
    return 0
if __name__=="__main__":
    try:sys.exit(main())
    except (OSError,RuntimeError,subprocess.CalledProcessError) as exc:print("Installation failed:",exc,file=sys.stderr);sys.exit(1)
