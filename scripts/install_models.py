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
import ssl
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
# Upstream republished them on 2026-12-28 adding README and license files.
OPUS_MODELS = {
    "en-es": ("https://object.pouta.csc.fi/Tatoeba-MT-models/eng-spa/opus-2021-02-19.zip",
              "40d836e14538419576744a42594be39af5a54c2fdf62090f752a1009f651a31f"),
    "es-en": ("https://object.pouta.csc.fi/Tatoeba-MT-models/spa-eng/opus-2021-02-19.zip",
              "3fd4c99a2ecb0d135030fdbbd780d74d8e3393a8489326d9cafacff2d0c94b7a"),
}
WHISPER = ("whisper-tiny", "whisper-base", "whisper-small")
HF_REVISIONS = {
    "Systran/faster-whisper-tiny": "d90ca5fe260221311c53c58e660288d3deb8d356",
    "Systran/faster-whisper-small": "536b0662742c02347bc0e980a01041f333bce120",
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
    for component in WHISPER:
        whisper = present(f"{component}/LICENSE", f"{component}/README.md")
        if whisper:
            records.append({"component": component,
                            "source": f"https://huggingface.co/Systran/faster-{component}",
                            "artifacts": whisper, "components": [component]})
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


def tls_context():
    """HTTPS context for urllib: certifi's CA bundle plus the system store.

    urllib alone trusts only certificates already present in the OS store.
    On Windows that store is filled lazily, so a valid server chain can fail
    with CERTIFICATE_VERIFY_FAILED. Hugging Face downloads already use certifi
    through requests; the OPUS download now does too. Verification stays on,
    and corporate proxy CAs installed in the system store are still trusted.
    """
    try:
        import certifi
        context = ssl.create_default_context(cafile=certifi.where())
        context.load_default_certs()
        return context
    except (ImportError, OSError):
        return ssl.create_default_context()


def download_archive(pair, url, expected, archive):
    print(f"Downloading translation {pair}: {url}", flush=True)
    if archive.is_symlink():
        raise ValueError("Invalid archive cache")
    offset = archive.stat().st_size if archive.exists() else 0
    if offset and sha256(archive) == expected:
        return
    request = urllib.request.Request(url, headers={"Range": f"bytes={offset}-"}) if offset else url
    try:
        with urllib.request.urlopen(request, timeout=60, context=tls_context()) as response:
            final = urllib.parse.urlparse(response.geturl())
            if final.scheme != "https" or final.hostname != "object.pouta.csc.fi":
                raise RuntimeError("Unexpected OPUS download destination")
            resume = offset and getattr(response, "status", 200) == 206
            if resume and not response.headers.get("Content-Range", "").startswith(f"bytes {offset}-"):
                raise RuntimeError("Invalid OPUS resume offset")
            total = offset if resume else 0
            with archive.open("ab" if resume else "wb") as out:
                while chunk := response.read(1024*1024):
                    total += len(chunk)
                    if total > MAX_ARCHIVE:
                        raise RuntimeError("OPUS archive exceeds limit")
                    out.write(chunk)
                    if total % (8*1024**2) < len(chunk):
                        print(f"Downloading {pair} · {total//1048576} MiB", flush=True)
    except (OSError, urllib.error.URLError) as exc:
        raise RuntimeError(f"Translation {pair} download failed at {url}: {exc}") from exc
    if sha256(archive)!=expected:
        archive.unlink()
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



def fetch_whisper(stage, records, component="whisper-base"):
    from huggingface_hub import snapshot_download
    repo="Systran/faster-"+component
    print(f"Downloading speech recognition: {repo}",flush=True)
    patterns=["config.json","model.bin","tokenizer.json","vocabulary.*","preprocessor_config.json","README.md","LICENSE"]
    # Use the standard Hugging Face cache, so a failed later stage does not
    # force a second transfer of Whisper. Copy files, not cache symlinks.
    snapshot=Path(snapshot_download(repo_id=repo,revision=HF_REVISIONS[repo],
        allow_patterns=patterns,token=False))
    whisper=stage/component;whisper.mkdir()
    for pattern in patterns:
        for path in snapshot.glob(pattern):
            if path.is_file():shutil.copyfile(path,whisper/path.name)
    for name in ("config.json","model.bin","tokenizer.json","vocabulary.txt"):
        if not (whisper/name).is_file():raise RuntimeError(f"Whisper snapshot missing {name}")
    records[repo] = HF_REVISIONS[repo]


def fetch_pair(stage, records, pair, cache=None):
    url, expected = OPUS_MODELS[pair]
    converter=Path(sysconfig.get_path("scripts"))/("ct2-opus-mt-converter.exe" if sys.platform=="win32" else "ct2-opus-mt-converter")
    if not frozen() and not converter.is_file():raise RuntimeError("CTranslate2 converter missing in the active Python environment; install locks/local.txt")
    convert=command("ctranslate2.converters.opus_mt") if frozen() else [str(converter)]
    target=stage/pair; target.mkdir()
    source=target/"source";source.mkdir()
    archive = cache / (expected + ".part") if cache else target / "original.zip"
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
    for filename in ("model.bin", "config.json", "shared_vocabulary.json"):
        if not (target / "ct2" / filename).is_file():
            raise RuntimeError("Incomplete CTranslate2 output")


def fetch_voice(stage, records, name):
    from huggingface_hub import hf_hub_download
    prefix = next(prefix for prefix, voice in VOICES if name == voice)
    repo = "rhasspy/piper-voices"
    rev = records[repo] = HF_REVISIONS[repo]
    print(f"Downloading voice: {name}",flush=True)
    for suffix in (".onnx",".onnx.json"):
        downloaded=hf_hub_download(repo_id=repo,revision=rev,filename=prefix+"/"+name+suffix,token=False)
        shutil.copyfile(downloaded,stage/(name+suffix))
    card=hf_hub_download(repo_id=repo,revision=rev,filename=prefix+"/MODEL_CARD",token=False)
    shutil.copyfile(card,stage/(name+".MODEL_CARD"))


def fetch(stage, records, component, cache=None):
    require_model_python()
    if component in WHISPER:
        fetch_whisper(stage, records, component)
    elif component in OPUS_MODELS:
        fetch_pair(stage, records, component, cache)
    else:
        fetch_voice(stage, records, component)


def install(destination):
    require_model_python()
    if destination.exists():
        raise RuntimeError("Destination exists; verify it or choose a separate empty location")
    destination.parent.mkdir(parents=True, exist_ok=True)
    records = {}
    with tempfile.TemporaryDirectory(prefix="vox-models-", dir=destination.parent) as temp:
        stage = Path(temp) / "models"
        stage.mkdir()
        for component in DEFAULT_COMPONENTS:
            fetch(stage, records, component)
        for cache in stage.rglob(".cache"):
            if cache.is_dir():shutil.rmtree(cache)
        files={p.relative_to(stage).as_posix():sha256(p) for p in sorted(stage.rglob("*")) if p.is_file()}
        (stage/"manifest.json").write_text(json.dumps({"repositories":records,"files":files,
                                                       "licenses":license_records(stage)},indent=2)+"\n")
        verify_manifest(stage)
        stage.rename(destination)

DEFAULT_COMPONENTS = ("whisper-base", *OPUS_MODELS, *(name for _, name in VOICES))
COMPONENTS = (*WHISPER, *DEFAULT_COMPONENTS[1:])


def belongs(name, component):
    return name.startswith(component + "/") if component in (*WHISPER, *OPUS_MODELS) else name in {
        component + suffix for suffix in (".onnx", ".onnx.json", ".MODEL_CARD")}


def change_bundle(root, action, component=None, source=None):
    """Stage only managed files, verify existing hashes, publish manifest last."""
    if action not in ("add", "remove", "upgrade", "import"):
        raise ValueError("Invalid bundle operation")
    if action != "upgrade" and component not in COMPONENTS:
        raise ValueError("Unknown component")
    if root.is_symlink():
        raise ValueError("Refusing linked model directory")
    root.mkdir(exist_ok=True, parents=True)
    lock = root / ".install-lock"
    lock.mkdir()
    try:
        with tempfile.TemporaryDirectory(dir=root.parent, prefix="vb-stage-") as temp:
            stage = Path(temp) / "new"
            stage.mkdir()
            manifest = root / "manifest.json"
            old = {"files": {}, "repositories": {}}
            if manifest.exists():
                if manifest.is_symlink() or manifest.stat().st_size > 4*1024**2:
                    raise ValueError("Invalid manifest")
                old = json.loads(manifest.read_text(encoding="utf-8"))
                if "licenses" in old:
                    verify_manifest(root)
                else:
                    # Legacy manifests may gain license metadata only after every
                    # recorded hash has passed and its evidence is already present.
                    from voxbridge.manifest import verify_files
                    verify_files(root, old)
            if any(not any(belongs(name, c) for c in COMPONENTS) for name in old["files"]):
                raise ValueError("Bundle contains custom files. Manage them separately.")
            if action == "upgrade" and not old["files"]:
                raise ValueError("No installed manifest")
            selected = [n for n in old["files"] if component and belongs(n, component)]
            if action == "remove" and not selected:
                raise ValueError("Model is not managed")
            if action in ("add", "import") and selected:
                raise ValueError("Component already installed")
            records = dict(old.get("repositories", {}))
            def copy(src, name):
                file = src / name
                if file.is_symlink() or not file.resolve().is_relative_to(src.resolve()):
                    raise ValueError("Invalid managed file")
                out = stage / name
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, out)
            for name in old["files"]:
                if action != "remove" or name not in selected:
                    copy(root, name)
            if action == "add":
                fetch(stage, records, component, root)
            if action == "import":
                imported = verify_manifest(source)
                names = [name for name in imported["files"] if belongs(name, component)]
                if not names:
                    raise ValueError("Component missing from source bundle")
                for name in names:
                    copy(source, name)
                    if sha256(stage / name) != imported["files"][name]:
                        raise ValueError("Imported model changed during copy")
                records.update(imported.get("repositories", {}))
            if action in ("add", "import"):
                if component in WHISPER:
                    required = [component + "/" + f for f in ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")]
                elif component in OPUS_MODELS:
                    required = [component + "/" + f for f in ("source.spm", "target.spm", "ct2/model.bin", "ct2/config.json", "ct2/shared_vocabulary.json")]
                else:
                    required = [component + suffix for suffix in (".onnx", ".onnx.json", ".MODEL_CARD")]
                if any(not (stage / n).is_file() for n in required):
                    raise ValueError("Incomplete component")
            print("Verifying bundle", flush=True)
            files = {f.relative_to(stage).as_posix(): sha256(f) for f in stage.rglob("*") if f.is_file()}
            for name, digest in old["files"].items():
                if name in files and files[name] != digest:
                    raise ValueError("Existing model changed during update")
            new = stage / "manifest.json"
            if files:
                new.write_text(json.dumps(dict(files=files, repositories=records,
                                               licenses=license_records(stage)), indent=2), encoding="utf-8")
                verify_manifest(stage)
            added = files.keys() - old["files"].keys()
            removed = old["files"].keys() - files.keys()
            backup = Path(temp) / "backup"
            moved = []
            try:
                for name in sorted(added | removed):
                    target = root / name
                    if not target.resolve().is_relative_to(root.resolve()) or target.is_symlink():
                        raise ValueError("Invalid destination")
                    if name in added and target.exists():
                        raise ValueError("Unmanaged model file already exists")
                    src, dst = (stage / name, target) if name in added else (target, backup / name)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    src.rename(dst)
                    moved.append((dst, src))
                if files:
                    new.replace(manifest)
                else:
                    manifest.unlink()
            except BaseException:
                for src, dst in reversed(moved):
                    src.rename(dst)
                raise
    finally:
        lock.rmdir()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination",type=Path,default=data_root()/"models")
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--download",action="store_true",help="Explicitly download models from Hugging Face")
    mode.add_argument("--verify",action="store_true",help="Verify all manifest hashes")
    mode.add_argument("--component-action", choices=("add","remove","upgrade","import"))
    parser.add_argument("--component", choices=COMPONENTS)
    parser.add_argument("--source", type=Path)
    args=parser.parse_args();dest=args.destination.absolute()
    try:
        if args.download:install(dest)
        elif args.component_action:
            if args.component_action == "import" and not args.source:
                raise ValueError("Choose a verified source bundle")
            change_bundle(dest,args.component_action,args.component,args.source)
        else:verify_manifest(dest)
        print("Model files verified:",dest)
    except (RuntimeError,OSError,ImportError,ValueError,subprocess.SubprocessError) as exc:
        print("Install failed:",str(exc),file=sys.stderr);return 1
    return 0
if __name__=="__main__":sys.exit(main())
