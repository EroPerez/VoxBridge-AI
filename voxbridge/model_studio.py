"""Non-secret Studio preferences and local model inventory."""
import json
import os
from pathlib import Path
import tempfile

from .providers import load_config

PRESETS = {"fast": (1, 1), "balanced": (1, 2), "quality": (4, 4)}


def preferences(root, configs, update=None):
    path = root / ".studio-preferences.json"
    if update is None:
        try:
            update = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(update, dict):
                return {}
            return {k: v for k, v in update.items() if valid(k, v, configs)}
        except (OSError, ValueError):
            return {}
    if not isinstance(update, dict) or not all(valid(k, v, configs) for k, v in update.items()):
        raise ValueError("Preferencias de Studio inválidas")
    with tempfile.NamedTemporaryFile(mode="w", dir=root, delete=False) as tmp:
        json.dump(update, tmp)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    return update


def valid(key, value, configs):
    if not isinstance(value, str):
        return False
    if key == "theme":
        return value in ("dark", "light", "system")
    if key in ("call", "listen", "file"):
        return value in configs
    return key in ("callPreset", "listenPreset", "filePreset") and value in PRESETS


def inventory(root, configs):
    result = []
    for name, path in sorted(configs.items()):
        cfg, base = load_config(root / path)
        cloud = cfg.get("cloud", {}) if cfg.get("profile") == "hybrid" else {}
        asr, voice = cfg.get("asr", {}), cfg.get("tts", {})
        if not asr and not cloud.get("asr"):
            continue
        kind = voice.get("provider", "piper")
        hex_engine = asr.get("provider") == "hex"
        missing = []
        if cloud.get("asr"):
            engine = cloud.get("asr_model", "Cloud")
        elif hex_engine:
            engine = "Hex · modelo activo"
        else:
            model = base / asr.get("model", "")
            engine = "Faster Whisper · " + model.name.removeprefix("whisper-")
            if not all((model / f).is_file() for f in ("model.bin", "config.json", "tokenizer.json")):
                missing.append("Whisper")
        if cfg.get("manifest") and not (base / cfg["manifest"]).is_file():
            missing.append("manifiesto")
        if not cloud.get("translation"):
            for pair, spec in cfg.get("translation", {}).items():
                if not (base / spec["model"] / "model.bin").is_file():
                    missing.append(pair)
        if kind == "piper" and any(not (base / file).is_file() for file in voice.get("voices", {}).values()):
            missing.append("Piper")
        if kind == "xtts":
            if voice.get("consent") != "own_or_authorized_voice":
                missing.append("autorización")
            if not (base / voice.get("config", "")).is_file():
                missing.append("XTTS")
        result.append(dict(id=name, engine=engine, hex=hex_engine, missing=missing,
                           hybrid=cfg.get("profile") == "hybrid", voice=kind,
                           translation=cloud.get("translation_model", "Cloud") if cloud.get("translation")
                           else "OPUS-MT · " + " / ".join(cfg.get("translation", {}))))
    return result


def hex_catalog():
    from .hex_api import Hex
    try:
        client = Hex({}, Path.cwd())
        entries = client.request("GET", "/models", None, None, 200).get("models", [])
        return [{"name": item["name"][:100], "installed": item.get("installed") is True}
                for item in entries[:100] if isinstance(item, dict) and isinstance(item.get("name"), str)]
    except (RuntimeError, ValueError, OSError, TypeError, KeyError) as exc:
        raise ValueError("Comprueba la API local de Hex y su modelo de streaming.") from exc
