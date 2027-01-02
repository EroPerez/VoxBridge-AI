"""Non-secret Studio preferences and local model inventory."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import tempfile
import shutil

from .providers import (asr_problem, asr_sections, missing_asr_files, uses_asr, load_config, cloud_config_valid, missing_xtts_packages,
                        XTTS_PACKAGES, NEUTTS_PACKAGES, NEUTTS_FILES)  # NEUTTS_FILES redefined below with model constants
from .remote_tts import is_external, voice_problem
from .remote_s2s import is_external_s2s, s2s_problem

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
    if key == "cloud":
        return cloud_config_valid(value)
    if not isinstance(value, str):
        return False
    if key == "density":
        return value in ("compact", "comfortable")
    if key == "language":
        return value in ("auto", "es", "en")
    if key == "theme":
        return value in ("dark", "light", "system")
    if key in {use + field for use in ("call", "listen", "file")
               for field in ("", "Translation", "Voice", "AsrEs", "AsrEn")}:
        return value in configs
    return key in ("callPreset", "listenPreset", "filePreset") and value in PRESETS


def practice_voices(root, configs, platform):
    """Expose only configured local synthesis providers, including TTS-only profiles."""
    voices = []
    for name, path in sorted(configs.items()):
        cfg, base = load_config(root / path)
        if cfg.get("profile", "local") != "local":
            continue
        if name in ("whisper-tiny.example", "whisper-small.example", "parakeet.example", "parakeet-ultra.example"):
            continue  # These packaged variants only change recognition.
        spec = cfg.get("tts", {})
        provider = spec.get("provider", "piper")
        if provider == "flite" and platform.startswith("linux"):
            languages = ["en"]
        elif provider == "piper" and spec.get("voices"):
            languages = sorted(set(spec["voices"]) & {"en", "es"})
        elif provider in ("neutts", "xtts", "remote"):
            languages = ["en", "es"]
        else:
            continue
        if languages:
            voices.append(dict(id=name, provider=provider, languages=languages,
                               missing=voice_requirements(spec, base) + (missing_xtts_packages() if provider in ("neutts", "xtts") else [])))
    return voices


def neutts_ready(folder):
    """Require the three local NeuTTS Mini 1 GGUF files before offering synthesis."""
    if folder.is_symlink():
        return False
    try:
        return all(path.is_file() and path.stat().st_size > 0
                   for path in (folder / name for name in NEUTTS_FILES))
    except OSError:
        return False


def xtts_ready(folder, config):
    """Legacy XTTS check; the cloned engine is NeuTTS now."""
    return neutts_ready(folder)


def voice_requirements(voice, base):
    missing = []
    kind = voice.get("provider", "piper")
    if kind == "piper":
        files = voice.get("voices", {})
        if not files or any(not (base / (path + suffix)).is_file()
                            for path in files.values() for suffix in ("", ".json")):
            missing.append("Piper")
    elif kind == "remote":
        problem = voice_problem(voice, base)
        if problem:
            missing.append(problem)
    elif kind in ("neutts", "xtts"):
        if voice.get("consent") != "own_or_authorized_voice":
            missing.append("autorización")
        if not voice.get("model") or not neutts_ready(base / voice["model"]):
            missing.append("NeuTTS")
        if not voice.get("reference_transcript"):
            missing.append("transcripción de la muestra")
        reference = voice.get("reference_vault") or voice.get("reference_wav")
        if not reference or not (base / reference).is_file():
            missing.append("muestra de voz")
    return missing


def asr_label(section, base):
    provider = section.get("provider", "whisper")
    if provider == "hex":
        return "Hex · modelo activo"
    if provider == "parakeet":
        # Same provider and file layout; the model folder says which weights these are.
        return "Parakeet Ultra" if "ultra" in Path(section.get("model", "")).name.lower() else "Parakeet v3"
    return "Faster Whisper · " + (base / section.get("model", "")).name.removeprefix("whisper-")


def inventory(root, configs):
    result = []
    for name, path in sorted(configs.items()):
        cfg, base = load_config(root / path)
        cloud = cfg.get("cloud", {}) if cfg.get("profile") == "hybrid" else {}
        asr, voice = cfg.get("asr", {}), cfg.get("tts", {})
        server = cfg.get("s2st")
        if not asr and not cloud.get("asr") and server is None:
            continue
        kind = voice.get("provider", "piper")
        sections = asr_sections(cfg)
        hex_engine = uses_asr(cfg, "hex")
        missing = [asr_problem(cfg)] if asr_problem(cfg) else []
        manifest_missing = bool(cfg.get("manifest")) and not (base / cfg["manifest"]).is_file()
        # What each language needs from this profile's recogniser, for picks in Studio.
        recognisers = {}
        if cloud.get("asr"):
            engine = cloud.get("asr_model", "Cloud")
        elif server is not None and "asr" not in cfg:
            engine = ""
        else:
            labels = []
            for language, section in sections.items():
                label = asr_label(section, base)
                labels.append(label if language is None else language.upper() + ": " + label)
                problem = missing_asr_files(section, base)
                if section.get("provider") == "parakeet" and not find_spec("onnx_asr"):
                    problem = "Parakeet"  # optional engine: its package is not installed
                if problem and problem not in missing:
                    missing.append(problem)
                needs_manifest = manifest_missing and section.get("provider") != "parakeet"
                for spoken in ("es", "en") if language is None else (language,):
                    recognisers[spoken] = dict(missing=problem, manifest=needs_manifest)
            engine = " / ".join(labels)
        if manifest_missing:
            missing.append("manifiesto")
        if not cloud.get("translation"):
            for pair, spec in cfg.get("translation", {}).items():
                if not (base / spec["model"] / "model.bin").is_file():
                    missing.append(pair)
        if server is None or "tts" in cfg:
            missing.extend(voice_requirements(voice, base))
        packages = missing_xtts_packages() if kind in ("neutts", "xtts") else []
        missing.extend(packages)
        if server is not None:
            # One model covers every stage; the optional ASR only adds captions.
            engine, kind = "Voz a voz (S2ST)", "s2st"
            problem = s2s_problem(server)
            if problem:
                missing.append(problem)
        result.append(dict(s2st=server is not None, id=name, engine=engine, asr=recognisers, hex=hex_engine, missing=missing, missing_packages=packages,
                           hybrid=cfg.get("profile") == "hybrid", voice=kind,
                           remoteAsr=cloud.get("asr") is True,
                           localAsr=server is None and cloud.get("asr") is not True and bool(asr_sections(cfg)),
                           remoteVoice=is_external(voice) or is_external_s2s(server),
                           remoteTranslation=cloud.get("translation") is True,
                           translation="Incluida en S2ST" if server is not None else
                           cloud.get("translation_model", "Cloud") if cloud.get("translation")
                           else "OPUS-MT · " + " / ".join(cfg.get("translation", {}))))
    phoneme = phoneme_status(root)
    if phoneme["installed"]:
        result.append(dict(id="phoneme.local", engine="Modelo fonético · ONNX", hex=False,
                           missing=[] if phoneme["complete"] else ["phoneme"], hybrid=False,
                           voice="phoneme", remoteAsr=False, remoteTranslation=False,
                           translation="—", path=phoneme["path"]))
    return result


PHONEME_FILES = ("phonemes.onnx", "vocab.json", "manifest.json")


def phoneme_status(root):
    """Readiness of the local phoneme model used by pronunciation comparison."""
    folder = root / "models" / "phoneme"
    complete = folder.is_dir() and all((folder / f).is_file() for f in PHONEME_FILES)
    return {"installed": folder.is_dir(), "complete": complete, "path": str(folder)}


CLONE_PROFILE_RE = re.compile(r"clone-[\w-]+(?:-\d+)?\Z")


def clone_profiles(root):
    """Created clone profiles (config stems) with their reference path."""
    profiles = []
    for path in sorted((root / "configs").glob("clone-*.json")):
        if path.is_symlink() or not CLONE_PROFILE_RE.fullmatch(path.stem):
            continue
        try:
            cfg, _ = load_config(path)
        except (OSError, ValueError, TypeError, KeyError):
            continue
        if not isinstance(cfg.get("tts"), dict) or cfg["tts"].get("provider") not in ("neutts", "xtts"):
            continue
        profiles.append({"id": path.stem,
                         "reference": str(cfg.get("tts", {}).get("reference_wav", ""))})
    return profiles


def delete_clone_profile(root, name):
    """Delete a user-created clone profile config; refuses anything else."""
    if not isinstance(name, str) or not CLONE_PROFILE_RE.fullmatch(name):
        raise ValueError("Perfil de clonación no válido")
    folder = (root / "configs").resolve()
    path = folder / (name + ".json")
    if path.is_symlink() or path.parent != folder:
        raise ValueError("Perfil de clonación no válido")
    if not path.is_file():
        raise ValueError("El perfil ya no existe")
    cfg, _ = load_config(path)
    if cfg.get("tts", {}).get("provider") not in ("neutts", "xtts"):
        raise ValueError("Solo se pueden eliminar perfiles de clonación")
    path.unlink()
    return {"removed": name, "sample_removed": _remove_sample(root, cfg["tts"].get("reference_wav"))}


def _remove_sample(root, reference):
    """Delete the profile's sample only when Studio stored it and no other profile uses it."""
    if not reference:
        return False
    try:
        sample = Path(reference).expanduser()
        folder = (root / "voice-samples").resolve()
        if sample.is_symlink() or not sample.is_file() or sample.resolve().parent != folder:
            return False
        sample = sample.resolve()
        for other in (root / "configs").glob("*.json"):
            try:
                cfg, _ = load_config(other)
                used = cfg.get("tts", {}).get("reference_wav")
            except (OSError, ValueError, TypeError, KeyError):
                continue
            if used and Path(used).expanduser().resolve() == sample:
                return False
        sample.unlink()
        return True
    except OSError:
        return False


SERVER_PROFILE_RE = re.compile(r"server-[\w-]+\Z")
SERVER_KINDS = ("s2st", "tts-gufo", "tts-openai")


def _local_stages(translate=True):
    stages = {"asr": {"model": "../models/whisper-base"}}
    if translate:
        stages["translation"] = {
            pair: {"model": f"../models/{pair}/ct2", "source_spm": f"../models/{pair}/source.spm",
                   "target_spm": f"../models/{pair}/target.spm"} for pair in ("en-es", "es-en")}
    return stages


def server_profiles(root):
    """Editable fields of the server profiles created in Model Studio (no secrets)."""
    profiles = []
    for path in sorted((root / "configs").glob("server-*.json")):
        if path.is_symlink() or not SERVER_PROFILE_RE.fullmatch(path.stem):
            continue
        try:
            cfg, _ = load_config(path)
            if "s2st" in cfg:
                spec, kind = cfg["s2st"], "s2st"
            else:
                spec = cfg["tts"]
                kind = "tts-" + spec.get("format", "openai")
            if kind not in SERVER_KINDS:
                continue
            profiles.append(dict(
                id=path.stem, kind=kind, name=path.stem.removeprefix("server-"),
                base_url=spec.get("base_url", ""), model=spec.get("model", ""),
                voice=spec.get("voice", ""), speaker=spec.get("speaker", 0),
                format=spec.get("format", "gufo-s2st") if kind == "s2st" else "",
                reference=spec.get("reference_wav", ""), reference_text=spec.get("reference_text", ""),
                consent=spec.get("consent") == "own_or_authorized_voice",
                api_key_env=spec.get("api_key_env", ""), allow_lan=spec.get("allow_insecure_lan") is True,
                send_off_device=spec.get("send_reference_off_device") is True,
                transcripts=kind == "s2st" and "asr" in cfg))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    return profiles


def voice_samples(root):
    return [str(path.resolve()) for path in sorted((root / "voice-samples").glob("*.wav"), reverse=True)][:50]


def save_server_profile(root, data):
    """Create a server profile, or replace the one named by ``id``."""
    if not isinstance(data, dict) or data.get("kind") not in SERVER_KINDS:
        raise ValueError("Elige el tipo de servidor")

    def text(key, limit=512):
        value = data.get(key, "")
        if not isinstance(value, str) or len(value) > limit or "\x00" in value:
            raise ValueError("Campo no válido: " + key)
        return value.strip()

    kind = data["kind"]
    spec = {"base_url": text("base_url").rstrip("/")}
    env = text("api_key_env", 128)
    if env:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", env):
            raise ValueError("Escribe el nombre de la variable de entorno, no la clave")
        spec["api_key_env"] = env
    if data.get("allow_lan") is True:
        spec["allow_insecure_lan"] = True
    folder = (root / "configs").resolve()
    if kind == "s2st":
        speaker = data.get("speaker", 0)
        wire = data.get("format") or "gufo-s2st"
        spec.update(provider=wire, format=wire, speaker=speaker)
        problem = s2s_problem(spec)
        external = is_external_s2s(spec)
        cfg = _local_stages(translate=False) if data.get("transcripts") is True else {}
        cfg["s2st"] = spec
    else:
        spec.update(provider="remote", format=kind.removeprefix("tts-"), model=text("model", 128))
        if text("voice", 128):
            spec["voice"] = text("voice", 128)
        reference = text("reference", 4096)
        if reference and kind == "tts-gufo":
            path = Path(reference).expanduser()
            if not path.is_file() or path.suffix.lower() != ".wav":
                raise ValueError("Selecciona un archivo WAV de muestra que exista")
            spec["reference_wav"] = str(path.resolve())
            spec["reference_text"] = text("reference_text", 2000)
            if data.get("consent") is True:
                spec["consent"] = "own_or_authorized_voice"
            if data.get("send_off_device") is True:
                spec["send_reference_off_device"] = True
        problem = voice_problem(spec, folder)
        external = is_external(spec)
        cfg = _local_stages()
        cfg["tts"] = spec
    if problem:
        raise ValueError(problem)
    cfg = {"profile": "hybrid" if external else "local", **cfg}
    current = data.get("id")
    if current:
        if not isinstance(current, str) or not SERVER_PROFILE_RE.fullmatch(current):
            raise ValueError("Perfil de servidor no válido")
        out = folder / (current + ".json")
        if out.is_symlink() or not out.is_file():
            raise ValueError("El perfil ya no existe")
    else:
        slug = "".join(c if c.isalnum() else "-" for c in text("name", 80).lower()).strip("-")[:40] or "mi-servidor"
        out, number = folder / f"server-{slug}.json", 2
        while out.exists():
            out, number = folder / f"server-{slug}-{number}.json", number + 1
    with tempfile.NamedTemporaryFile(mode="w", dir=folder, suffix=".tmp", delete=False, encoding="utf-8") as tmp:
        json.dump(cfg, tmp, ensure_ascii=False, indent=2)  # owner-only by construction
    try:
        os.replace(tmp.name, out)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    return {"config": out.stem, "kind": kind}


def delete_server_profile(root, name):
    if not isinstance(name, str) or not SERVER_PROFILE_RE.fullmatch(name):
        raise ValueError("Perfil de servidor no válido")
    path = (root / "configs").resolve() / (name + ".json")
    if path.is_symlink() or not path.is_file():
        raise ValueError("El perfil ya no existe")
    path.unlink()
    return {"removed": name}


def hex_catalog():
    from .hex_api import Hex
    from .providers import ProviderError
    try:
        client = Hex({}, Path.cwd())
        entries = client.request("GET", "/models", None, None, 200, kind=(dict, list))
        if isinstance(entries, dict):  # Hex returns a bare list; keep the wrapped form working
            entries = entries.get("models", [])
        return [{"name": item["name"][:100], "installed": item.get("installed") is True}
                for item in entries[:100] if isinstance(item, dict) and isinstance(item.get("name"), str)]
    except FileNotFoundError as exc:
        raise ValueError("No se encontró la API local de Hex. Abre Hex y activa su API local.") from exc
    except ProviderError as exc:
        raise ValueError("Hex respondió con un error: " + str(exc)) from exc
    except (RuntimeError, ValueError, OSError, TypeError, KeyError) as exc:
        raise ValueError("Comprueba la API local de Hex y su modelo de streaming.") from exc


def hex_preflight(cfg, base=None):
    """Fail fast, in Spanish, before a session spawns workers if Hex cannot stream."""
    sections = [s for s in asr_sections(cfg).values() if s.get("provider") == "hex"]
    if not sections:
        return
    from .hex_api import Hex
    from .providers import ProviderError
    try:
        for section in sections:
            Hex(section, base or Path.cwd())
    except FileNotFoundError as exc:
        raise ValueError("No se encontró la API local de Hex. Abre Hex y activa su API local.") from exc
    except ProviderError as exc:
        raise ValueError("Hex no está listo: " + str(exc)) from exc
    except (RuntimeError, ValueError, OSError, TypeError, KeyError) as exc:
        raise ValueError("Comprueba la API local de Hex y su modelo de streaming.") from exc


def compose(root, configs, data):
    """Combine only registered profiles, keeping per-stage cloud flags and glossary."""
    names = (data["config"], data.get("translation", data["config"]), data.get("voice", data["config"]))
    if any(not isinstance(n, str) or n not in configs for n in names):
        raise ValueError("Selecciona perfiles válidos")
    whole = load_config(root / configs[names[0]])[0]
    if "s2st" in whole:
        return whole  # one model covers every stage: the other selectors do not apply
    if any("s2st" in load_config(root / configs[n])[0] for n in names[1:]):
        raise ValueError("Un perfil de voz a voz se elige como motor, no como traducción o voz")
    result = compose_stages(root, configs, names)
    picks = {language: data.get(key) for language, key in (("es", "asrEs"), ("en", "asrEn")) if data.get(key)}
    if not picks or (result.get("cloud") or {}).get("asr") is True:
        return result  # cloud transcription takes the place of any local recogniser
    return with_recognisers(root, configs, result, names[0], picks)


def with_recognisers(root, configs, result, engine, picks):
    """Give each language the recogniser of the profile picked for it (the engine's otherwise)."""
    sections = {}
    for language in ("es", "en"):
        name = picks.get(language, engine)
        if not isinstance(name, str) or name not in configs:
            raise ValueError("Selecciona perfiles válidos")
        cfg, base = load_config(root / configs[name])
        cloud = cfg.get("cloud", {}) if cfg.get("profile") == "hybrid" else {}
        found = asr_sections(cfg)
        section = found.get(None) or found.get(language)
        if not section or cloud.get("asr") is True or "s2st" in cfg:
            raise ValueError("El perfil elegido no incluye reconocimiento local para " + language.upper())
        if base != (root / "configs").resolve():
            raise ValueError("Las etapas deben compartir la carpeta de configuración")
        # Parakeet is installed outside the model bundle, so picking it must not
        # make a setup without a bundle manifest start requiring one.
        if language in picks and cfg.get("manifest") and section.get("provider") != "parakeet":
            if result.setdefault("manifest", cfg["manifest"]) != cfg["manifest"]:
                raise ValueError("Los manifiestos de los motores son incompatibles")
        sections[language] = section
    result["asr"] = sections["es"] if sections["es"] == sections["en"] else sections
    return result


def compose_stages(root, configs, names):
    if len(set(names)) == 1:
        return load_config(root / configs[names[0]])[0]
    result = {"profile": "local"}
    external = {}
    for key, name in zip(("asr", "translation", "tts"), names):
        cfg, base = load_config(root / configs[name])
        if base != (root / "configs").resolve():
            raise ValueError("Las etapas deben compartir la carpeta de configuración")
        cloud = cfg.get("cloud", {}) if cfg.get("profile") == "hybrid" else {}
        if key != "tts" and cloud.get(key) is True:
            result["profile"] = "hybrid"
            external[key] = True
            model = key + "_model"
            if model in cloud:
                external[model] = cloud[model]
        else:
            if not cfg.get(key):
                raise ValueError("El perfil no incluye " + key)
            result[key] = cfg[key]
            if key == "tts" and is_external(cfg[key]):
                result["profile"] = "hybrid"
            if cfg.get("manifest"):
                if result.setdefault("manifest", cfg["manifest"]) != cfg["manifest"]:
                    raise ValueError("Los manifiestos de los motores son incompatibles")
            if key == "translation" and cfg.get("glossary"):
                result["glossary"] = cfg["glossary"]
    if external:
        result["cloud"] = external
    return result


NEUTTS_MODEL = "neuphonic/neutts-mini-1"
NEUTTS_FILES = ("neutts-backbone-q8_0.gguf", "neutts-decoder-q8_0.gguf",
                "neutts-voice-encoder-q8_0.gguf")
NEUTTS_LICENSE = "NeuTTS Open License 1.1 (modelo, gated en Hugging Face) — revisa términos antes de usar"
# Backwards-compatible aliases.
XTTS_MODEL, XTTS_LICENSE = NEUTTS_MODEL, NEUTTS_LICENSE


def clone_status(root):
    """Read-only readiness report for local voice cloning (no downloads)."""
    model = root / "models" / "neutts"
    missing = missing_xtts_packages()
    return {
        "engine": not missing, "partial": bool(missing) and len(missing) < len(NEUTTS_PACKAGES),
        "missing_packages": missing,
        "model": neutts_ready(model),
        "model_dir": str(model),
        "license": NEUTTS_LICENSE,
        "repo": NEUTTS_MODEL,
    }


CLONE_SAMPLE_LIMITS = {"min_seconds": 3.0, "max_seconds": 60.0, "max_bytes": 16 * 1024 * 1024}


def save_clone_sample(root, audio, now=None):
    """Validate a WAV recorded in Studio and keep it only inside this install.

    Returns the absolute path (to pass as `reference` to create_clone_profile)
    and the duration. Nothing leaves the machine.
    """
    import io
    import time
    import wave
    if not isinstance(audio, (bytes, bytearray)) or not 44 < len(audio) <= CLONE_SAMPLE_LIMITS["max_bytes"]:
        raise ValueError("La grabación debe pesar entre 44 bytes y 16 MiB")
    if audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        raise ValueError("La grabación no es un WAV válido")
    try:
        with wave.open(io.BytesIO(bytes(audio))) as reader:
            channels, width, rate, frames = (reader.getnchannels(), reader.getsampwidth(),
                                             reader.getframerate(), reader.getnframes())
    except (wave.Error, EOFError) as exc:
        raise ValueError("La grabación no es un WAV válido") from exc
    if channels not in (1, 2) or width != 2 or rate < 16000:
        raise ValueError("La grabación debe ser PCM de 16 bits a 16 kHz o más")
    seconds = frames / rate
    if seconds < CLONE_SAMPLE_LIMITS["min_seconds"]:
        raise ValueError("La grabación es demasiado corta. Graba al menos 6 segundos")
    if seconds > CLONE_SAMPLE_LIMITS["max_seconds"]:
        raise ValueError("La grabación es demasiado larga. El máximo es 60 segundos")
    directory = root / "voice-samples"
    directory.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    out = directory / f"muestra-{stamp}.wav"
    i = 2
    while out.exists():
        out = directory / f"muestra-{stamp}-{i}.wav"
        i += 1
    out.write_bytes(bytes(audio))
    return {"path": str(out.resolve()), "seconds": round(seconds, 1)}


def create_clone_profile(root, data):
    """Write a local NeuTTS config that references a user-chosen authorized sample.

    The reference WAV is referenced in place (never uploaded/copied by the app).
    Consent is explicit and stored in the profile so runtime fails closed when
    it is missing.
    """
    if not isinstance(data, dict):
        raise ValueError("Datos de clonación no válidos")
    if data.get("consent") is not True:
        raise ValueError("Confirma que es tu voz o que tienes autorización explícita")
    name = str(data.get("name", "")).strip() or "mi-voz"
    slug = "".join(c.lower() if c.isalnum() else "-" for c in name).strip("-")[:40] or "mi-voz"
    ref = Path(str(data.get("reference", ""))).expanduser()
    if not ref.is_file():
        raise ValueError("Selecciona un archivo WAV de muestra que exista")
    if ref.suffix.lower() != ".wav":
        raise ValueError("La muestra debe ser un archivo WAV")
    transcript = str(data.get("reference_transcript", "")).strip()
    if not 1 <= len(transcript) <= 2000:
        raise ValueError("NeuTTS necesita la transcripción exacta de la muestra para clonar la voz")
    # Keep size bounded; cloning reads it locally but this avoids accidental huge picks.
    try:
        size = ref.stat().st_size
    except OSError as exc:
        raise ValueError("No se pudo leer la muestra seleccionada") from exc
    if size <= 0 or size > 64 * 1024 * 1024:
        raise ValueError("La muestra WAV debe pesar entre 1 byte y 64 MiB")
    cfg = {
        "profile": "local",
        "asr": {"model": "../models/whisper-base"},
        "translation": {
            "en-es": {"model": "../models/en-es/ct2", "source_spm": "../models/en-es/source.spm", "target_spm": "../models/en-es/target.spm"},
            "es-en": {"model": "../models/es-en/ct2", "source_spm": "../models/es-en/source.spm", "target_spm": "../models/es-en/target.spm"},
        },
        "tts": {
            "provider": "neutts",
            "model": "../models/neutts",
            "reference_wav": str(ref.resolve()),
            "reference_transcript": transcript,
            "consent": "own_or_authorized_voice",
            # Neutral voices for the incoming route: the clone speaks only the
            # user's outgoing side, received translations stay neutral.
            "voices": {"en": "../models/en_US-lessac-medium.onnx",
                       "es": "../models/es_ES-sharvard-medium.onnx"},
        },
    }
    out = root / "configs" / f"clone-{slug}.json"
    if out.exists():
        # don't overwrite silently; pick a unique suffix
        i = 2
        while (root / "configs" / f"clone-{slug}-{i}.json").exists():
            i += 1
        out = root / "configs" / f"clone-{slug}-{i}.json"
    out.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"config": out.stem, "path": str(out), "reference": str(ref.resolve())}


def bundle_info(root):
    from scripts.install_models import COMPONENTS, belongs
    directory = root / "models"
    manifest = directory / "manifest.json"
    try:
        if manifest.stat().st_size > 4*1024**2:
            raise ValueError("Invalid manifest")
        meta = json.loads(manifest.read_text(encoding="utf-8"))
        files = meta["files"]
        if not isinstance(files, dict):
            raise ValueError("Invalid manifest")
    except FileNotFoundError:
        meta, files = {}, {}
    except (OSError, ValueError, TypeError, KeyError):
        return {"error": "Manifiesto ilegible", "items": []}
    items = []
    for component in COMPONENTS:
        paths = [directory / n for n in files if belongs(n, component)]
        size = 0
        complete = bool(paths)
        for path in paths:
            if not path.resolve().is_relative_to(directory.resolve()) or not path.is_file():
                complete = False
            else:
                size += path.stat().st_size
        items.append(dict(id=component, installed=bool(paths), complete=complete, bytes=size))
    xtts = directory / "neutts"
    xtts_size, xtts_done = 0, neutts_ready(xtts)
    if xtts.is_dir() and not xtts.is_symlink():
        for path in xtts.rglob("*"):
            try:
                if path.is_file() and not path.is_symlink():
                    xtts_size += path.stat().st_size
            except OSError:
                pass
    # The clone model lives in models/neutts, outside the hashed manifest bundle,
    # listed here so every local model shows up in one place.
    items.append(dict(id="neutts", installed=xtts.is_dir(), complete=xtts_done, bytes=xtts_size, external=True))
    try:
        free = shutil.disk_usage(root).free
    except OSError:
        free = None
    try:
        ram = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (AttributeError, ValueError, OSError):
        ram = None
    return dict(items=items, legacy=bool(files and "licenses" not in meta),
                cpu=os.cpu_count() or 1, ram=ram, free=free)
