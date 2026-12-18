"""Integrity checks for the explicit local model bundle."""
import hashlib
import json
from pathlib import Path
import re

def sha256(path):
    digest=hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):digest.update(chunk)
    return digest.hexdigest()

def verify_manifest(directory):
    root=Path(directory).resolve()
    src=root/"manifest.json"
    if not src.is_file() or src.stat().st_size>4*1024*1024:
        raise ValueError("Missing or oversized model manifest")
    manifest=json.loads(src.read_text(encoding="utf-8"))
    files=manifest.get("files") if isinstance(manifest,dict) else None
    if not isinstance(files,dict) or not files:
        raise ValueError("Empty or invalid model manifest")
    for name,expected in files.items():
        relative=Path(name)
        if relative.is_absolute() or ".." in relative.parts or not isinstance(expected,str) or not re.fullmatch(r"[a-f0-9]{64}",expected):
            raise ValueError("Invalid manifest entry")
        p=(root/relative).resolve()
        if not p.is_relative_to(root) or not p.is_file() or sha256(p)!=expected:
            raise ValueError(f"Model hash mismatch: {name}")
    return manifest
