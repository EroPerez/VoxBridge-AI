#!/usr/bin/env python3
"""Explicit installation of fixed upstream model families, provenance and integrity manifest.
No runtime downloads. Does not overwrite an existing model directory.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
import tempfile
import shutil
import urllib.request
import urllib.parse
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from voxbridge.manifest import sha256, verify_manifest
from voxbridge.python_compat import require_model_python
from voxbridge.runtime import data_root, frozen, command

def install(destination):
    require_model_python()
    from huggingface_hub import HfApi,snapshot_download,hf_hub_download
    converter=Path(sysconfig.get_path("scripts"))/("ct2-opus-mt-converter.exe" if sys.platform=="win32" else "ct2-opus-mt-converter")
    if not frozen() and not converter.is_file():raise RuntimeError("CTranslate2 converter missing in the active Python environment; install requirements-local.txt")
    convert=command("ctranslate2.converters.opus_mt") if frozen() else [str(converter)]
    api=HfApi(token=False)
    if destination.exists():raise RuntimeError("Destination exists; verify it or choose a separate empty location")
    destination.parent.mkdir(parents=True,exist_ok=True)
    records={}
    with tempfile.TemporaryDirectory(prefix="vox-models-",dir=destination.parent) as temp:
        stage=Path(temp)/"models";stage.mkdir()
        def revision(repo):
            sha=api.model_info(repo,token=False).sha
            if len(sha)!=40 or any(c not in "0123456789abcdef" for c in sha):
                raise RuntimeError("Cannot pin repository revision")
            records[repo]=sha;return sha
        repo="Systran/faster-whisper-base"
        snapshot_download(repo_id=repo,revision=revision(repo),local_dir=stage/"whisper-base",
            allow_patterns=["config.json","model.bin","tokenizer.json","vocabulary.*","preprocessor_config.json","README.md"],token=False)
        for pair,opus_pair in (("en-es","eng-spa"),("es-en","spa-eng")):
            target=stage/pair; target.mkdir()
            source=target/"source";source.mkdir()
            url=f"https://object.pouta.csc.fi/Tatoeba-MT-models/{opus_pair}/opus-2020-08-18.zip"
            archive=target/"original.zip"
            with urllib.request.urlopen(url,timeout=60) as response,archive.open("xb") as out:
                final=urllib.parse.urlparse(response.geturl())
                if final.scheme!="https" or final.hostname!="object.pouta.csc.fi":
                    raise RuntimeError("Unexpected OPUS download destination")
                total=0
                while chunk:=response.read(1024*1024):
                    total+=len(chunk)
                    if total>2*1024**3:raise RuntimeError("OPUS archive exceeds limit")
                    out.write(chunk)
            records[url]=sha256(archive)
            with zipfile.ZipFile(archive) as z:
                total=0
                for item in z.infolist():
                    name=Path(item.filename).name
                    if item.is_dir() or not name.endswith((".npz",".yml",".yaml",".spm",".md",".txt")):continue
                    total+=item.file_size
                    if total>2*1024**3:raise RuntimeError("OPUS extracted files exceed limit")
                    with z.open(item) as src,(source/name).open("xb") as dst:shutil.copyfileobj(src,dst)
            subprocess.run([*convert,"--model_dir",str(source),"--output_dir",
                           str(target/"ct2"),"--quantization","int8"],check=True,timeout=600)
            for f in ("source.spm","target.spm"):shutil.copyfile(source/f,target/f)
            shutil.rmtree(source);archive.unlink()
        repo="rhasspy/piper-voices";rev=revision(repo)
        for prefix,name in (("en/en_US/lessac/medium","en_US-lessac-medium"),("es/es_ES/sharvard/medium","es_ES-sharvard-medium")):
            for suffix in (".onnx",".onnx.json"):
                downloaded=hf_hub_download(repo_id=repo,revision=rev,filename=prefix+"/"+name+suffix,token=False)
                shutil.copyfile(downloaded,stage/(name+suffix))
            card=hf_hub_download(repo_id=repo,revision=rev,filename=prefix+"/MODEL_CARD",token=False)
            shutil.copyfile(card,stage/(name+".MODEL_CARD"))
        for cache in stage.rglob(".cache"):
            if cache.is_dir():shutil.rmtree(cache)
        files={str(p.relative_to(stage)):sha256(p) for p in sorted(stage.rglob("*")) if p.is_file()}
        (stage/"manifest.json").write_text(json.dumps({"repositories":records,"files":files},indent=2)+"\n")
        verify_manifest(stage)
        stage.rename(destination)
def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination",type=Path,default=data_root()/"models")
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--download",action="store_true",help="Explicitly download models from Hugging Face")
    mode.add_argument("--verify",action="store_true",help="Verify all manifest hashes")
    args=parser.parse_args();dest=args.destination.resolve()
    try:
        if args.download:install(dest)
        else:verify_manifest(dest)
        print("Model files verified:",dest)
    except (RuntimeError,OSError,ImportError,ValueError,subprocess.SubprocessError) as exc:
        print("Install failed:",str(exc),file=sys.stderr);return 1
    return 0
if __name__=="__main__":sys.exit(main())
