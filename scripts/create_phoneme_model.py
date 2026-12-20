#!/usr/bin/env python3
"""Create the local phoneme model (ONNX) used by "Practicar pronunciación".

Takes a wav2vec2-style CTC phoneme checkpoint (default: the espeak phoneme
model from Hugging Face, or any local checkpoint folder), exports it to
``phonemes.onnx`` and writes ``vocab.json`` plus a hash/licence ``manifest.json``
so VoxBridge can verify it. The download is explicit and the destination is
never overwritten. The result is smoke-tested through ``PhonemeModel``.

Requires requirements-phoneme.txt (torch, transformers, onnx).
"""
import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from voxbridge.manifest import sha256, verify_manifest
from voxbridge.runtime import data_root

DEFAULT_REPO="facebook/wav2vec2-lv-60-espeak-cv-ft"
SAMPLE_RATE=16000
MAX_CHECKPOINT=4*1024**3


def resolve_source(source, revision):
    """Return (local folder, source URL, repository record)."""
    local=Path(source).expanduser()
    if local.is_dir():
        return local.resolve(),None,{str(local.name):"local-checkpoint"}
    from huggingface_hub import model_info, snapshot_download
    print("Downloading: resolving phoneme checkpoint revision",flush=True)
    sha=model_info(source,revision=revision,token=False).sha
    print(f"Downloading phoneme checkpoint: {source}@{sha[:12]}",flush=True)
    folder=Path(snapshot_download(repo_id=source,revision=sha,token=False,
        allow_patterns=["config.json","preprocessor_config.json","vocab.json","*.safetensors","pytorch_model.bin","README.md","LICENSE*"]))
    return folder,"https://huggingface.co/"+source,{source:sha}


def check_vocab(folder):
    vocab=folder/"vocab.json"
    if not vocab.is_file():raise ValueError("The checkpoint has no vocab.json (CTC phoneme vocabulary)")
    mapping=json.loads(vocab.read_text(encoding="utf-8"))
    if not isinstance(mapping,dict) or not 2<=len(mapping)<=2000 or set(mapping.values())!=set(range(len(mapping))) or "<pad>" not in mapping:
        raise ValueError("vocab.json must be a contiguous CTC vocabulary that contains <pad>")
    return mapping


def export_onnx(folder, target):
    import torch
    from transformers import Wav2Vec2ForCTC
    model=Wav2Vec2ForCTC.from_pretrained(str(folder),local_files_only=True).eval()
    mapping=check_vocab(folder)
    if model.config.vocab_size!=len(mapping):
        raise ValueError(f"Checkpoint outputs {model.config.vocab_size} classes but vocab.json has {len(mapping)}")
    class Wrapper(torch.nn.Module):
        def __init__(self,inner):
            super().__init__();self.inner=inner
        def forward(self,input_values):
            return self.inner(input_values).logits
    dummy=torch.randn(1,SAMPLE_RATE*2)
    kwargs=dict(input_names=["input_values"],output_names=["logits"],opset_version=17,
                dynamic_axes={"input_values":{0:"batch",1:"samples"},"logits":{0:"batch",1:"frames"}})
    print("Converting: exporting ONNX on CPU (this can take several minutes)",flush=True)
    with torch.no_grad():
        try:torch.onnx.export(Wrapper(model),(dummy,),str(target),dynamo=False,**kwargs)
        except TypeError:torch.onnx.export(Wrapper(model),(dummy,),str(target),**kwargs)


def smoke_test(stage):
    """Run a synthetic second of audio through the real loader path."""
    import numpy as np
    from voxbridge.pronunciation import PhonemeModel
    model=PhonemeModel(stage)
    t=np.arange(SAMPLE_RATE)/SAMPLE_RATE
    tone=(np.sin(2*np.pi*220*t)*.3*32767).astype("<i2").tobytes()
    model.recognize(tone)


def create(destination, source=DEFAULT_REPO, revision=None):
    destination=destination.absolute()
    if destination.exists():
        raise RuntimeError("Destination exists; choose an empty location")
    destination.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="vox-phoneme-",dir=destination.parent) as temp:
        stage=Path(temp)/"phoneme"
        stage.mkdir()
        folder,url,records=resolve_source(source,revision)
        check_vocab(folder)
        print("Converting to ONNX",flush=True)
        export_onnx(folder,stage/"phonemes.onnx")
        shutil.copyfile(folder/"vocab.json",stage/"vocab.json")
        evidence=[]
        for name in ("LICENSE","LICENSE.txt","README.md"):
            if (folder/name).is_file():
                shutil.copyfile(folder/name,stage/name);evidence.append(name)
        if not evidence:
            raise RuntimeError("The checkpoint has no LICENSE or README.md; licence provenance is required")
        print("Verifying phoneme files and license",flush=True)
        files={p.name:sha256(p) for p in sorted(stage.iterdir()) if p.is_file()}
        record={"component":"phoneme-model","source":url or "https://huggingface.co/local-checkpoint",
                "artifacts":evidence,"components":["phonemes.onnx","vocab.json"]}
        (stage/"manifest.json").write_text(json.dumps({"repositories":records,"files":files,"licenses":[record]},indent=2)+"\n",encoding="utf-8")
        verify_manifest(stage)
        print("Verifying phoneme model",flush=True)
        smoke_test(stage)
        stage.rename(destination)
    print("Phoneme model verified:",destination,flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination",type=Path,default=data_root()/"models"/"phoneme")
    parser.add_argument("--source",default=DEFAULT_REPO,help="Hugging Face repo id or a local checkpoint folder")
    parser.add_argument("--revision",default=None,help="Repo revision; the resolved commit is recorded in the manifest")
    parser.add_argument("--consent",action="store_true",help="Confirm the explicit download and licence review")
    args=parser.parse_args()
    if not args.consent and not Path(args.source).expanduser().is_dir():
        print("Install failed: pass --consent to download the checkpoint (review its licence first)",file=sys.stderr);return 1
    try:
        create(args.destination,args.source,args.revision)
    except (RuntimeError,OSError,ImportError,ValueError) as exc:
        print("Install failed:",str(exc),file=sys.stderr);return 1
    return 0


if __name__=="__main__":sys.exit(main())
