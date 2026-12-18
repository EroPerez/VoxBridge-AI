#!/usr/bin/env python3
"""Explicit installation of fixed upstream model families, provenance and integrity manifest.
No runtime downloads. Does not overwrite an existing model directory.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import shutil

ROOT=Path(__file__).resolve().parents[1]
def sha256(path):
    digest=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):digest.update(chunk)
    return digest.hexdigest()

def verified_manifest(directory):
    manifest=json.loads((directory/"manifest.json").read_text())
    for name,expected in manifest["files"].items():
        p=(directory/name).resolve()
        if not p.is_relative_to(directory.resolve()) or not p.is_file() or sha256(p)!=expected:
            raise RuntimeError(f"Model hash mismatch: {name}")
    return manifest

def install(destination):
    from huggingface_hub import HfApi,snapshot_download,hf_hub_download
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
        for pair in ("en-es","es-en"):
            repo="Helsinki-NLP/opus-mt-"+pair
            target=stage/pair; target.mkdir()
            source=target/"source"
            snapshot_download(repo_id=repo,revision=revision(repo),local_dir=source,
                allow_patterns=["*.json","*.spm","*.safetensors","README.md"],token=False)
            if not (source/"model.safetensors").is_file():
                raise RuntimeError(f"No safetensors weights for {repo}; refusing pickle")
            env={**os.environ,"HF_HUB_OFFLINE":"1","TRANSFORMERS_OFFLINE":"1"}
            subprocess.run(["ct2-transformers-converter","--model",str(source),"--output_dir",
                           str(target/"ct2"),"--quantization","int8"],check=True,env=env,timeout=600)
            # Retain only tokenizer files and license/readme, not the pre-conversion model.
            (source/"model.safetensors").unlink()
            for f in ("source.spm","target.spm"):shutil.copyfile(source/f,target/f)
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
        verified_manifest(stage)
        stage.rename(destination)
def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination",type=Path,default=ROOT/"models")
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--download",action="store_true",help="Explicitly download models from Hugging Face")
    mode.add_argument("--verify",action="store_true",help="Verify all manifest hashes")
    args=parser.parse_args();dest=args.destination.resolve()
    try:
        if args.download:install(dest)
        else:verified_manifest(dest)
        print("Model files verified:",dest)
    except (RuntimeError,OSError,ImportError,ValueError,subprocess.SubprocessError) as exc:
        print("Install failed:",str(exc),file=sys.stderr);return 1
    return 0
if __name__=="__main__":sys.exit(main())
