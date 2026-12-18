#!/usr/bin/env python3
"""Explicit installation of fixed upstream model families, provenance and integrity manifest.
No runtime downloads. Does not overwrite an existing model directory.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import sysconfig
import tempfile
import shutil
import urllib.request
import urllib.parse
import urllib.error
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from voxbridge.manifest import sha256, verify_manifest
from voxbridge.python_compat import require_model_python
from voxbridge.runtime import data_root, frozen, command

# Official Helsinki-NLP/Tatoeba-Challenge archives. Both 2020-08-18
# artifacts were removed upstream (HTTP 404). These are the successor
# small bilingual models, verified by downloading the complete archives.
OPUS_MODELS = {
    "en-es": ("https://object.pouta.csc.fi/Tatoeba-MT-models/eng-spa/opus-2021-02-19.zip",
              "f76bd91280deb275a36ccee61c1069e7808badd3e19ac73f0def08f18aaf896d"),
    "es-en": ("https://object.pouta.csc.fi/Tatoeba-MT-models/spa-eng/opus-2021-02-19.zip",
              "9e8424c19bc86992b7d723c23d07193933e7c53d67f551ae3471af6065cc64f6"),
}
HF_REVISIONS = {
    "Systran/faster-whisper-base": "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66",
    "rhasspy/piper-voices": "f91ed70ea42ea6cd64ed84e69e1d005dade0b9d7",
}
VOICES = (("en/en_US/lessac/medium", "en_US-lessac-medium"),
          ("es/es_ES/sharvard/medium", "es_ES-sharvard-medium"))
MAX_ARCHIVE = 2 * 1024**3


def license_records(stage):
    """Record upstream license provenance from the artifacts actually staged."""
    def present(*names):
        return [n for n in names if (stage / n).is_file()]
    records = []
    whisper = present("whisper-base/LICENSE", "whisper-base/README.md")
    if whisper:
        records.append({"component": "whisper-base",
                        "source": "https://huggingface.co/Systran/faster-whisper-base",
                        "artifacts": whisper, "components": ["whisper-base"]})
    for pair, (url, _) in OPUS_MODELS.items():
        found = present(f"{pair}/LICENSE", f"{pair}/README.md")
        if found:
            records.append({"component": pair, "source": url,
                            "artifacts": found, "components": [pair]})
    cards = present(*[f"{name}.MODEL_CARD" for _, name in VOICES])
    voice_files = present(*[f"{name}.{suffix}" for _, name in VOICES
                            for suffix in ("onnx", "onnx.json")])
    if cards or voice_files:
        records.append({"component": "piper-voices",
                        "source": "https://huggingface.co/rhasspy/piper-voices",
                        "artifacts": cards, "components": voice_files})
    if not records:
        raise RuntimeError("No license artifacts found in the staged bundle")
    return records


def download_archive(pair, url, expected, archive):
    print(f"Downloading translation {pair}: {url}", flush=True)
    try:
        with urllib.request.urlopen(url,timeout=60) as response,archive.open("xb") as out:
            final=urllib.parse.urlparse(response.geturl())
            if final.scheme!="https" or final.hostname!="object.pouta.csc.fi":
                raise RuntimeError("Unexpected OPUS download destination")
            total=0
            while chunk:=response.read(1024*1024):
                total+=len(chunk)
                if total>MAX_ARCHIVE:raise RuntimeError("OPUS archive exceeds limit")
                out.write(chunk)
    except (OSError, urllib.error.URLError) as exc:
        raise RuntimeError(f"Translation {pair} download failed at {url}: {exc}") from exc
    if sha256(archive)!=expected:
        raise RuntimeError(f"Translation {pair} archive SHA-256 mismatch; refusing conversion")
    print(f"Translation {pair}: archive SHA-256 verified", flush=True)


def extract_archive(archive, source):
    with zipfile.ZipFile(archive) as z:
        total=0
        for item in z.infolist():
            name=Path(item.filename).name
            if item.is_dir() or not (name=="LICENSE" or name.endswith((".npz",".yml",".yaml",".spm",".md",".txt"))):continue
            total+=item.file_size
            if total>MAX_ARCHIVE:raise RuntimeError("OPUS extracted files exceed limit")
            with z.open(item) as src,(source/name).open("xb") as dst:shutil.copyfileobj(src,dst)
    for name in ("decoder.yml","source.spm","target.spm"):
        if not (source/name).is_file():raise RuntimeError(f"OPUS archive missing {name}")



def install(destination):
    require_model_python()
    from huggingface_hub import snapshot_download,hf_hub_download
    converter=Path(sysconfig.get_path("scripts"))/("ct2-opus-mt-converter.exe" if sys.platform=="win32" else "ct2-opus-mt-converter")
    if not frozen() and not converter.is_file():raise RuntimeError("CTranslate2 converter missing in the active Python environment; install requirements-local.txt")
    convert=command("ctranslate2.converters.opus_mt") if frozen() else [str(converter)]
    if destination.exists():raise RuntimeError("Destination exists; verify it or choose a separate empty location")
    destination.parent.mkdir(parents=True,exist_ok=True)
    records={}
    with tempfile.TemporaryDirectory(prefix="vox-models-",dir=destination.parent) as temp:
        stage=Path(temp)/"models";stage.mkdir()
        records.update(HF_REVISIONS)
        repo="Systran/faster-whisper-base"
        print(f"Downloading speech recognition: {repo}",flush=True)
        patterns=["config.json","model.bin","tokenizer.json","vocabulary.*","preprocessor_config.json","README.md","LICENSE"]
        # Use the standard Hugging Face cache, so a failed later stage does not
        # force a second transfer of Whisper. Copy files, not cache symlinks.
        snapshot=Path(snapshot_download(repo_id=repo,revision=HF_REVISIONS[repo],
            allow_patterns=patterns,token=False))
        whisper=stage/"whisper-base";whisper.mkdir()
        for pattern in patterns:
            for path in snapshot.glob(pattern):
                if path.is_file():shutil.copyfile(path,whisper/path.name)
        for name in ("config.json","model.bin","tokenizer.json","vocabulary.txt"):
            if not (whisper/name).is_file():raise RuntimeError(f"Whisper snapshot missing {name}")
        for pair,(url,expected) in OPUS_MODELS.items():
            target=stage/pair; target.mkdir()
            source=target/"source";source.mkdir()
            archive=target/"original.zip"
            download_archive(pair,url,expected,archive)
            records[url]=expected
            extract_archive(archive,source)
            print(f"Converting translation {pair} to CTranslate2 INT8",flush=True)
            subprocess.run([*convert,"--model_dir",str(source),"--output_dir",
                           str(target/"ct2"),"--quantization","int8"],check=True,timeout=600)
            for f in ("source.spm","target.spm"):shutil.copyfile(source/f,target/f)
            for name in ("LICENSE","README.md"):
                if (source/name).is_file():shutil.copyfile(source/name,target/name)
            shutil.rmtree(source);archive.unlink()
        repo="rhasspy/piper-voices";rev=HF_REVISIONS[repo]
        for prefix,name in VOICES:
            print(f"Downloading voice: {name}",flush=True)
            for suffix in (".onnx",".onnx.json"):
                downloaded=hf_hub_download(repo_id=repo,revision=rev,filename=prefix+"/"+name+suffix,token=False)
                shutil.copyfile(downloaded,stage/(name+suffix))
            card=hf_hub_download(repo_id=repo,revision=rev,filename=prefix+"/MODEL_CARD",token=False)
            shutil.copyfile(card,stage/(name+".MODEL_CARD"))
        for cache in stage.rglob(".cache"):
            if cache.is_dir():shutil.rmtree(cache)
        files={p.relative_to(stage).as_posix():sha256(p) for p in sorted(stage.rglob("*")) if p.is_file()}
        (stage/"manifest.json").write_text(json.dumps({"repositories":records,"files":files,
                                                       "licenses":license_records(stage)},indent=2)+"\n")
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
