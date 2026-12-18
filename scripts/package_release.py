"""Create deterministic source release ZIP and SHA-256; no private data/model weights."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import zipfile

ROOT=Path(__file__).resolve().parents[1]

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",required=True)
    parser.add_argument("--revision",default="HEAD")
    args=parser.parse_args()
    path=Path(args.output).expanduser().resolve()
    if path.suffix.lower()!=".zip" or path.exists():parser.error("Select a new .zip file")
    digestpath=path.with_suffix(".zip.sha256")
    if digestpath.exists():parser.error("Checksum file already exists")
    revision=subprocess.check_output(["git","rev-parse","--verify",args.revision+"^{commit}"],cwd=ROOT,text=True).strip()
    if len(revision)!=40:raise RuntimeError("Unexpected Git revision")
    payload=subprocess.check_output(["git","archive","--format=zip","--prefix=VoxBridge-AI/",revision],cwd=ROOT)
    with path.open("xb") as f:f.write(payload)
    try:
        with zipfile.ZipFile(path) as z:
            if z.testzip() is not None:raise RuntimeError("Archive integrity verification failed")
            for name in ("install_desktop.py","install-linux.sh","install-macos.sh","install-windows.ps1"):
                if "VoxBridge-AI/scripts/"+name not in z.namelist():raise RuntimeError("Installer missing from archive: "+name)
            if any("/models/" in n or "/.venv/" in n or n.endswith((".vbv",".wav")) for n in z.namelist()):
                raise RuntimeError("Unexpected model, environment or private audio in archive")
        with digestpath.open("x",encoding="ascii") as f:
            f.write(hashlib.sha256(payload).hexdigest()+"  "+path.name+"\n")
    except Exception:
        path.unlink(missing_ok=True)
        raise
    print(path,revision)
if __name__=="__main__":main()
