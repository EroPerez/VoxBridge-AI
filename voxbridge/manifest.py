"""Integrity checks for the explicit local model bundle."""
import hashlib
import json
from pathlib import Path
import re


def sha256(path):
    digest=hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_licenses(manifest, files):
    """Require recorded, hash-checked license provenance for every component."""
    records=manifest.get("licenses")
    if not isinstance(records,list) or not records:
        raise ValueError("Model manifest missing license records; rerun scripts/install_models.py --download")
    components={Path(name).parts[0] for name in files}
    covered=set()
    for record in records:
        if not isinstance(record,dict):
            raise ValueError("Invalid license record")
        component,source,artifacts,declared=(record.get("component"),record.get("source"),
                                             record.get("artifacts"),record.get("components"))
        if not isinstance(component,str) or not component.strip():
            raise ValueError("License record missing component")
        if not isinstance(source,str) or not source.startswith("https://"):
            raise ValueError("License record source must be an HTTPS URL")
        if not isinstance(artifacts,list) or not artifacts or not all(isinstance(a,str) for a in artifacts):
            raise ValueError("License record missing artifacts")
        for artifact in artifacts:
            if artifact not in files:
                raise ValueError("License artifact not covered by manifest hashes: "+artifact)
        if not isinstance(declared,list) or not declared or not all(isinstance(c,str) for c in declared):
            raise ValueError("License record missing components")
        unknown=[c for c in declared if c not in components]
        if unknown:
            raise ValueError("License record references unknown model components: "+", ".join(unknown))
        covered.update(declared)
    evidence={a for record in records for a in record["artifacts"] if isinstance(a,str)}
    missing=sorted((components-covered)-evidence)
    if missing:
        raise ValueError("Model components without license records: "+", ".join(missing))


def verify_manifest(directory):
    root=Path(directory).resolve()
    src=root/"manifest.json"
    if not src.is_file() or src.stat().st_size>4*1024*1024:
        raise ValueError("Missing or oversized model manifest")
    manifest=json.loads(src.read_text(encoding="utf-8"))
    verify_files(root, manifest)
    verify_licenses(manifest, manifest["files"])
    return manifest


def verify_files(root, manifest):
    files=manifest.get("files") if isinstance(manifest,dict) else None
    if not isinstance(files,dict) or not files:
        raise ValueError("Empty or invalid model manifest")
    for name,expected in files.items():
        relative=Path(name)
        if relative.is_absolute() or relative.drive or relative.as_posix() != name or "\\" in name or ".." in relative.parts or not isinstance(expected,str) or not re.fullmatch(r"[a-f0-9]{64}",expected):
            raise ValueError("Invalid manifest entry")
        p=(root/relative).resolve()
        if not p.is_relative_to(root) or not p.is_file() or sha256(p)!=expected:
            raise ValueError(f"Model hash mismatch: {name}")
