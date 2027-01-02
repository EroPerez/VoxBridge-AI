"""Loopback-only desktop studio. No remote access, recording or analytics."""
import argparse
import http.client
from urllib.parse import urlsplit
from collections import deque
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import importlib.util
import ipaddress
import tempfile
import os
import json
from pathlib import Path
import secrets
import shutil
import re
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
import webbrowser

from .model_studio import (PRESETS, inventory, practice_voices, preferences, hex_catalog,
                           hex_preflight, compose, bundle_info, xtts_ready, neutts_ready)
from .pipeline import Route
from .path_picker import pick_path
from .version import app_version
from .providers import (asr_problem, asr_sections, missing_asr_files, uses_asr, load_config, text_limit, ProviderError, CLOUD_DEFAULTS, CLOUD_FIELDS,
                        CLOUD_KEY_SERVICE, cloud_api_key, cloud_key_user, cloud_config_valid, cloud_base_url,
                        hex_cli_path, missing_xtts_packages)
from .history import HistoryStore, default_db, unlock_passphrase

from .runtime import command as child_command, data_root, frozen, initialize_data
from . import desktop_window
from . import system_output

ROOT = data_root()
ASSETS = Path(__file__).parent / "ui"
CONFIGS = {p.stem: str(p.relative_to(ROOT)) for p in (ROOT / "configs").glob("*.json")}
LIVE_SUPPORTED = sys.platform.startswith("linux") or sys.platform in ("win32", "darwin")
# Audio backends Studio drives. Each one must satisfy the CLI contract in
# docs/audio-backends.md (discovery JSON + session protocol + invariants).
BACKENDS = {"linux": "pipewire-pulse", "darwin": "coreaudio", "win32": "wasapi"}


def jack_opt_in() -> bool:
    """Opt-in Linux JACK backend (VOXBRIDGE_LINUX_BACKEND=jack, backlog F1-06)."""
    return (sys.platform.startswith("linux")
            and os.environ.get("VOXBRIDGE_LINUX_BACKEND", "").strip().lower() == "jack")


SIGNALING_TOKEN = "signaling-admin.token"


def signaling_installed() -> bool:
    """The optional mobile-call server needs aiohttp (locks/signaling.txt)."""
    return all(importlib.util.find_spec(name) is not None for name in ("aiohttp","segno","zeroconf"))


def lan_ip():
    """Best-effort primary IPv4 of this host, used only to suggest the mobile
    server bind address. The UDP connect sends no packets."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.settimeout(0.5)
            probe.connect(("8.8.8.8", 80))
            return probe.getsockname()[0]
    except OSError:
        return None


def reveal_folder(path):
    """Open a folder in the desktop file manager. User-initiated only; no shell."""
    if sys.platform == "darwin":
        cmd = ["open", str(path)]
    elif sys.platform == "win32":
        cmd = ["explorer", str(path)]
    else:
        cmd = ["xdg-open", str(path)]
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def certs_installed() -> bool:
    """Local TLS certificate generation needs cryptography (locks/cert.txt)."""
    return importlib.util.find_spec("cryptography") is not None


def clone_runtime_available() -> bool:
    """True when the NeuTTS engine is importable here: source .venv with --clone
    or the clone installer variant, which bundles it. Plain frozen builds and
    plain source installs do not have it."""
    return importlib.util.find_spec("neutts") is not None


def mobile_profile_problem(root, configs, name):
    """Clear reason why a profile cannot serve mobile private inference.

    The signaling worker loads asr+translator+tts from the profile at startup;
    anything missing there would only surface as a cryptic worker crash after
    the server already reported itself running. An empty string means the
    profile is ready to serve mobile calls.
    """
    if name not in configs:
        return "Selecciona un perfil conocido"
    try:
        cfg, base = load_config(root / configs[name])
    except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
        return "El perfil de modelos no se puede leer: " + str(exc)[:120]
    if cfg.get("profile", "local") != "local":
        return "El procesamiento privado requiere un perfil local, no híbrido"
    if cfg.get("manifest") and not (base / cfg["manifest"]).is_file():
        return "Falta el manifiesto de modelos del perfil"
    server = cfg.get("s2st")
    if server is not None:
        from .remote_s2s import is_external_s2s, s2s_problem
        if is_external_s2s(server):
            return "El móvil solo admite un servidor de voz a voz en este equipo"
        problem = asr_problem(cfg)
        if problem:
            return problem
        try:
            hex_preflight(cfg, base)  # the optional recogniser may be Hex
        except ValueError as exc:
            return str(exc)
        for section in asr_sections(cfg).values():
            missing = missing_asr_files(section, base)
            if missing:
                return "Falta el modelo " + missing + " del perfil"
        return s2s_problem(server)
    problem = asr_problem(cfg)
    if problem:
        return problem
    sections = asr_sections(cfg)
    if not sections:
        return "El perfil no incluye transcripción de voz"
    for section in sections.values():
        provider = section.get("provider", "whisper")
        if provider == "hex":
            try:
                hex_preflight(cfg, base)
            except ValueError as exc:
                return str(exc)
        elif provider != "whisper":
            return "El móvil solo admite transcripción local Whisper o Hex"
        elif missing_asr_files(section, base):
            return "Falta el modelo Whisper del perfil"
    translation = cfg.get("translation") or {}
    if not translation:
        return "El perfil no incluye traducción"
    for pair, spec in translation.items():
        if not (base / spec["model"] / "model.bin").is_file():
            return "Falta el modelo OPUS-MT " + str(pair).upper() + " del perfil"
    tts = cfg.get("tts") or {}
    kind = tts.get("provider", "piper")
    if kind == "piper":
        voices = tts.get("voices") or {}
        if not voices:
            return "El perfil no incluye voces"
        for lang, voice in voices.items():
            if not (base / voice).is_file():
                return "Falta la voz Piper " + str(lang).upper() + " del perfil"
    elif kind in ("neutts", "xtts"):
        if tts.get("consent") != "own_or_authorized_voice":
            return "El perfil de clonación no conserva el consentimiento de la muestra"
        if not neutts_ready(base / tts.get("model", "")):
            return "Falta el modelo NeuTTS del perfil"
        reference = tts.get("reference_wav") or tts.get("reference_vault")
        if not reference or not (base / reference).is_file():
            return "Falta la muestra de voz del perfil de clonación"
        if not tts.get("reference_transcript"):
            return "Falta la transcripción de la muestra en el perfil de clonación"
        if missing_xtts_packages():
            return "Faltan paquetes del motor de clonación (NeuTTS)"
    elif kind == "remote":
        from .remote_tts import is_external, voice_problem
        if is_external(tts):
            return "El móvil solo admite una voz servida en este equipo"
        return voice_problem(tts, base)
    elif kind != "flite":
        return "Proveedor de voz no admitido en el móvil"
    return ""


def mobile_configs(root, configs):
    """Profile stems the mobile server can actually serve right now."""
    return [name for name in sorted(configs) if not mobile_profile_problem(root, configs, name)]


def _write_private(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.chmod(path, 0o600)


def _leaf_fresh(path, address):
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    try:
        cert = x509.load_pem_x509_certificate(Path(path).read_bytes())
        sans = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        if ipaddress.ip_address(str(address)) not in sans.get_values_for_type(x509.IPAddress):
            return False
        return cert.not_valid_after_utc - datetime.now(timezone.utc) > timedelta(days=30)
    except (OSError, ValueError, KeyError):
        return False


def local_certificates(address):
    """Return (cert, key, ca) PEM paths for serving `address`.

    One private CA lives under certs/ and signs one leaf per address; leaves
    respect the browser 398-day ceiling and are reissued when stale or missing.
    No key or certificate ever leaves this machine.
    """
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    directory = ROOT / "certs"
    directory.mkdir(mode=0o700, exist_ok=True)
    ca_key, ca_cert = directory / "local-ca.key", directory / "local-ca.pem"
    if not (ca_key.is_file() and ca_cert.is_file()):
        ca_key_obj = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "VoxBridge local CA")])
        now = datetime.now(timezone.utc)
        ca_cert_obj = (x509.CertificateBuilder()
                       .subject_name(name).issuer_name(name)
                       .public_key(ca_key_obj.public_key())
                       .serial_number(x509.random_serial_number())
                       .not_valid_before(now - timedelta(minutes=5))
                       .not_valid_after(now + timedelta(days=3650))
                       .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
                       .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False,
                                                    key_encipherment=False, data_encipherment=False,
                                                    key_agreement=False, key_cert_sign=True,
                                                    crl_sign=True, encipher_only=False,
                                                    decipher_only=False), critical=True)
                       .sign(ca_key_obj, hashes.SHA256()))
        _write_private(ca_key, ca_key_obj.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption()))
        ca_cert.write_bytes(ca_cert_obj.public_bytes(serialization.Encoding.PEM))
    ca_cert_obj = x509.load_pem_x509_certificate(ca_cert.read_bytes())
    ca_key_obj = serialization.load_pem_private_key(ca_key.read_bytes(), password=None)
    tag = str(address).replace(":", "_").replace(".", "-")
    cert_path, key_path = directory / f"leaf-{tag}.pem", directory / f"leaf-{tag}.key"
    if not (cert_path.is_file() and key_path.is_file() and _leaf_fresh(cert_path, address)):
        leaf_key_obj = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        now = datetime.now(timezone.utc)
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, str(address))])
        leaf_cert_obj = (x509.CertificateBuilder()
                         .subject_name(subject).issuer_name(ca_cert_obj.subject)
                         .public_key(leaf_key_obj.public_key())
                         .serial_number(x509.random_serial_number())
                         .not_valid_before(now - timedelta(minutes=5))
                         .not_valid_after(now + timedelta(days=390))
                         .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                         .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
                                                      key_encipherment=True, data_encipherment=False,
                                                      key_agreement=False, key_cert_sign=False,
                                                      crl_sign=False, encipher_only=False,
                                                      decipher_only=False), critical=True)
                         .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]),
                                        critical=False)
                         .add_extension(x509.SubjectAlternativeName([
                             x509.IPAddress(ipaddress.ip_address(str(address))),
                             x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                             x509.DNSName("localhost")]), critical=False)
                         .sign(ca_key_obj, hashes.SHA256()))
        _write_private(key_path, leaf_key_obj.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption()))
        cert_path.write_bytes(leaf_cert_obj.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path, ca_cert


def build_command(action, data):
    if not isinstance(data, dict):
        raise ValueError("Invalid request")
    if action == "hex":
        if data.get("strict"):raise ValueError("Hex host integration cannot run under strict network isolation")
        return child_command("voxbridge", "hex-import", (ROOT / Path(data["input"]).expanduser()).resolve())
    config = data.get("config")
    if config not in CONFIGS:
        raise ValueError("Select a configuration")
    path = ROOT / CONFIGS[config]
    cfg = compose(ROOT, CONFIGS, data)
    if data.get("strict") and uses_asr(cfg, "hex"):
        raise ValueError("Hex requiere acceso local. Desactiva el aislamiento de red estricto o elige Whisper.")
    if data.get("strict") and (cfg.get("tts", {}).get("provider") == "remote" or "s2st" in cfg):
        raise ValueError("La voz remota usa la red. Desactiva el aislamiento de red estricto o elige una voz local.")
    hex_preflight(cfg, ROOT / "configs")
    cloud = cfg.get("profile") == "hybrid"
    if cloud and data.get("cloud") is not True:
        raise ValueError("Explicit cloud permission required")
    if data.get("strict") and (cloud or not sys.platform.startswith("linux")):
        raise ValueError("Strict isolation requires Linux and local configuration")
    source, target = data.get("mine"), data.get("theirs")
    Route(source, target, "normalize" if source == target else "translate")
    common = ["--config", str(path)] + (["--allow-cloud"] if cloud else [])
    if action == "file":
        src = Path(data["input"]).expanduser().resolve()
        dst = Path(data["output"]).expanduser().resolve()
        if not src.is_file() or dst.exists() or dst.suffix.lower() != ".wav":
            raise ValueError("Select an existing input and a new WAV output")
        args = ["--source", source, "--target", target, "--input", str(src), "--output", str(dst)]
        command = child_command("voxbridge", "process")
        strict_action = "process"
    elif action == "start":
        if not LIVE_SUPPORTED or data.get("consent") is not True:
            raise ValueError("Unsupported platform or capture permission missing")
        listen = data.get("sessionMode","call") == "listen"
        if data.get("sessionMode","call") not in ("call","listen"):
            raise ValueError("Invalid session mode")
        if listen and not sys.platform.startswith("linux"):
            raise ValueError("Content listening mode currently requires Linux")
        out_mode, in_mode = ("mute" if listen else data.get("outMode")), data.get("inMode")
        if listen and in_mode not in ("translate","captions","normalize"):
            raise ValueError("Select translation or captions for content")
        Route(source, target, out_mode)
        Route(target, source, in_mode)
        raw = bool({"original", "captions"} & {out_mode, in_mode})
        if raw and data.get("original") is not True:
            raise ValueError("Explicit original-audio routing permission required")
        keys = ["headphones"] if listen else ["mic", "headphones"]
        if sys.platform in ("win32", "darwin"):
            keys += ["call-speaker", "send"]
        args = []
        for key in keys:
            value = data.get(key)
            if not isinstance(value, str) or not value.strip() or len(value) > 1024 or any(ord(c) < 32 for c in value):
                raise ValueError("Select all required audio endpoints")
            args += ["--" + key, value]
        if sys.platform == "win32":
            command = child_command("adapters.windows.bridge")
        elif sys.platform == "darwin":
            command = child_command("adapters.macos.bridge", "start")
        elif jack_opt_in():
            command = child_command("adapters.jack.bridge", "start")
        else:
            command = child_command("adapters.linux.bridge", "start")
        args += ["--my-language", source, "--their-language", target, "--out-mode", out_mode,
                 "--in-mode", in_mode, "--confirm-processed-audio", "--json-events"]
        if listen:args += ["--listen-only"]
        delay = None if listen else data.get("echoDelay")
        if delay is not None:
            if type(delay) is not int or not 0 <= delay <= 400:
                raise ValueError("Echo delay must be 0–400 ms")
            args += ["--echo-delay-ms", str(delay)]
        silence = data.get("vadSilenceMs")
        if silence is not None:
            if type(silence) is not int or not 100 <= silence <= 1000:
                raise ValueError("VAD silence window must be 100–1000 ms")
            args += ["--vad-silence-ms", str(silence)]
        segment = data.get("maxSegmentMs")
        if segment is not None:
            if type(segment) is not int or not 160 <= segment <= 8000:
                raise ValueError("Max segment length must be 160–8000 ms")
            args += ["--max-segment-ms", str(segment)]
        stream = data.get("streamCaptions", False)
        if not isinstance(stream, bool):
            raise ValueError("streamCaptions must be a boolean")
        if stream:
            args += ["--stream-captions"]
        if raw:
            args += ["--confirm-original-audio"]
        if data.get("captions") is True:
            args += ["--show-captions"]
        strict_action = "live"
    else:
        raise ValueError("Unknown operation")
    if data.get("strict"):
        from .offline import command as offline_command
        return offline_command(path, strict_action, args)
    return command + args + common


def cloud_state():
    """Non-secret cloud provider preferences plus where the API key resolves from."""
    cfg = dict(CLOUD_DEFAULTS)
    stored = preferences(ROOT, CONFIGS).get("cloud") or {}
    cfg.update({field: stored[field] for field in CLOUD_FIELDS if field in stored})
    try:
        _, source = cloud_api_key(cfg)
    except ProviderError:
        source = None
    return {**{field: cfg[field] for field in CLOUD_FIELDS}, "key_source": source}


HISTORY_VIEW_LIMIT = 1000  # segments rendered in the browser; longer meetings are exported


def history_action(action, data):
    """History endpoints for Studio: metadata lists without a key, transcripts only
    through the unlocked store, and every response bounded like the CLI contracts."""
    from .history import HistoryStore, default_db, unlock_passphrase
    from .history_export import FORMATS, format_session
    if not isinstance(data, dict):
        raise ValueError("Solicitud no válida")
    profile = data.get("profile")
    if not isinstance(profile, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", profile):
        raise ValueError("Indica un nombre de perfil válido (letras, números, - o _).")
    db = default_db()
    if action == "history-list":
        # Listings stay metadata-only, exactly like a locked store's CLI list.
        return {"sessions": HistoryStore(db).list_sessions() if db.is_file() else []}
    if action != "history-search":
        session = data.get("session")
        if not isinstance(session, int) or isinstance(session, bool) or session < 1:
            raise ValueError("Selecciona una reunión válida.")
    if not db.is_file():
        raise ValueError("Aún no hay historial; crea un perfil de historial primero.")
    if action == "history-delete":
        HistoryStore(db).delete_session(session)
        return {"ok": True}
    store = HistoryStore(db, unlock_passphrase(profile=profile))
    try:
        if action == "history-search":
            term = data.get("term")
            if not isinstance(term, str) or not 1 <= len(term.strip()) <= 120:
                raise ValueError("Indica un término de búsqueda (1-120 caracteres).")
            return {"meetings": store.search(term)}
        meeting = store.get_session(session)
        if action == "history-get":
            if len(meeting["segments"]) > HISTORY_VIEW_LIMIT:
                raise ValueError("La reunión es demasiado larga para verla aquí; expórtala en su lugar.")
            return {"session": meeting}
        fmt = data.get("format")
        if fmt not in FORMATS:
            raise ValueError("Formato no válido.")
        content = format_session(meeting, fmt, mono=bool(data.get("mono")))
        return {"filename": "voxbridge-reunion-%d.%s" % (session, fmt), "content": content}
    finally:
        store.close()


def test_cloud_connection(data):
    """Check only the saved catalog. Never forward credentials through redirects."""
    if data.get("cloud") is not True or data.get("strict") is not False:
        raise ValueError("Se requiere permiso externo sin aislamiento de red estricto.")
    cfg = cloud_state()
    url = urlsplit(cloud_base_url(cfg))
    if (not url.hostname or url.username is not None or url.query or url.fragment or
            (url.scheme != "https" and url.hostname not in ("localhost", "127.0.0.1"))):
        raise ValueError("URL de proveedor no válida.")
    key, _ = cloud_api_key(cfg)
    if cfg["provider"] == "gemini":
        headers = {"x-goog-api-key": key}
    elif cfg["provider"] == "anthropic":
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    else:
        headers = {"Authorization": "Bearer " + key}
    connection = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    client = connection(url.hostname, url.port, timeout=30)
    try:
        client.request("GET", url.path.rstrip("/") + "/models", headers=headers)
        response = client.getresponse()
        if response.status in (401, 403):
            raise ValueError("El proveedor rechazó la clave o sus permisos.")
        if response.status != 200:
            raise ValueError(f"Catálogo no disponible (HTTP {response.status}).")
        catalog = json.loads(response.read(2_000_001))
        field = "models" if cfg["provider"] == "gemini" else "data"
        if not isinstance(catalog, dict) or not isinstance(catalog.get(field), list):
            raise ValueError("El proveedor no devolvió un catálogo compatible.")
    except (OSError, http.client.HTTPException, UnicodeError, json.JSONDecodeError):
        raise ValueError("No se pudo consultar el catálogo. Revisa la URL y la conexión.") from None
    finally:
        client.close()


def list_devices():
    if not LIVE_SUPPORTED:
        return {"sources": [], "sinks": []}
    def discover(cmd, **kwargs):
        try:
            return subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=12, **kwargs)
        except subprocess.TimeoutExpired:
            raise ValueError("Device discovery timed out. Check the audio service and try Detectar again.") from None
    if sys.platform == "darwin":
        result = discover(child_command("adapters.macos.bridge", "devices"))
        if result.returncode:
            raise ValueError("Install the macOS audio dependencies (locks/macos.txt) and check CoreAudio access.")
        return json.loads(result.stdout)
    cmd = (child_command("voxbridge.windows_devices") if sys.platform == "win32"
           else child_command("adapters.jack.bridge", "devices", "--json-devices") if jack_opt_in()
           else child_command("adapters.linux.bridge", "devices", "--json-devices"))
    result = discover(cmd, cwd=ROOT)
    if result.returncode:
        detail = (result.stderr or "").strip()[:240]
        raise ValueError("Device discovery failed. " +
                         (detail or "Check native adapter, audio service and dependencies."))
    if sys.platform.startswith("linux"):
        return json.loads(result.stdout)
    devices = {"sources": [], "sinks": []}
    group = None
    label = ""
    for line in result.stdout.splitlines():
        if line.strip() in ("SOURCES", "CAPTURE"):
            group = "sources"
        elif line.strip() in ("SINKS", "RENDER"):
            group = "sinks"
        elif group and line.strip():
            value = line.strip()
            if sys.platform == "win32":
                if line.startswith("    "):
                    devices[group].append({"id": value, "name": label or value})
                else:
                    label = value
            elif not value.startswith("voxbridge_") and not value.endswith(".monitor"):
                devices[group].append({"id": value, "name": value})
    return devices


# Only known lifecycle codes can become structured child diagnostics.
def preview_failure(stderr, strict):
    """Actionable reason for a failed voice preview without echoing arbitrary child output."""
    lines = (stderr or b"").decode("utf-8", errors="replace").strip().splitlines()
    last = lines[-1] if lines else ""
    base = "Speech preview failed; check model paths and dependencies"
    if last.startswith("Speech preview failed:"):
        reason = re.sub(r"(?:[A-Za-z]:)?[\\/][^\s:;,)\"']+", "<ruta>", last.split(":", 1)[1]).strip()[:160]
        base += " (" + reason + ")" if reason else ""
    if strict:
        base += ". El aislamiento de red estricto está activo: desactívalo en Configuración si tu sistema no admite el sandbox"
    return base


ENGINE_DIAGNOSTICS = {
    "engine_loading": ("info", "engine", "Loading inference providers"),
    "engine_ready": ("success", "engine", "Inference providers initialized"),
}


def classify_log(line):
    """Classify legacy adapter stdout without interpreting arbitrary text as HTML."""
    if line.startswith("ACTIVE"):
        return "success", "audio", "capture_active"
    if line.startswith("Call microphone:"):
        return "info", "routing", "route_microphone"
    if line.startswith("Call speaker:"):
        return "info", "routing", "route_speaker"
    lower=line.lower()
    # Recoverable adapter notices (route grace, stream reconnect) are warnings.
    if lower.startswith("voxbridge: audio ") and ("retrying" in lower or "reconnecting" in lower):
        return "warning", "runtime", None
    if lower.startswith(("voxbridge:", "error:", "traceback", "fatal", "exception")):
        return "error", "runtime", None
    if lower.startswith(("warning", "cleanup warning", "warn:", "deprecationwarning")):
        return "warning", "runtime", None
    return "info", "runtime", None


class Session:
    def __init__(self):
        self.lock = threading.RLock()
        self.child = None
        self.session_file = None
        self.status = "idle"
        self.operation = ""
        self.started = None
        self.events = deque(maxlen=500)
        self.sequence = 0
        self.mobile_id = ""
        self.microphone_muted = False
        self.microphone_pending = None
        self.microphone_sequence = 0
        self.microphone_ack = threading.Event()
        self.mobile_route = {}
        self.call_routes = None
        self.previous_output = None
        self.previous_input = None
        self.moved_apps = []
        self.routed_app = ""
        self.levels = None
        self.session_mode = "call"
        self.endpoints = {}
        self.last_contact = time.monotonic()
        self.recorder = None
        self.record_segments = []
        self.record_meta = None
        self.record_started = None

    def append(self, kind, **fields):
        self.sequence += 1
        self.events.append({"id": self.sequence, "kind": kind, "time": datetime.now(timezone.utc).isoformat(), **fields})

    def log(self, text, level="info", component="session", code=None, sensitive=False, **fields):
        self.append("log", text=text, level=level, component=component,
                    code=code, sensitive=sensitive, **fields)

    def snapshot(self):
        with self.lock:
            return dict(status=self.status, operation=self.operation, events=list(self.events),
                        temporary_output=bool(self.previous_output or self.previous_input or self.moved_apps),
                        routed_app=self.routed_app,
                        session_id=self.mobile_id,
                        microphone_muted=self.microphone_muted,
                        microphone_pending=self.microphone_pending is not None,
                        call_routes=self.call_routes if self.status == "active" else None,
                        session_mode=self.session_mode, endpoints=self.endpoints if self.status in ("starting","active","stopping") else {},
                        levels=self.levels if self.status == "active" else None,
                        recording=self.recorder is not None,
                        elapsed=int(time.monotonic() - self.started) if self.started is not None else 0)

    def prepare_recording(self, data):
        if data.get("record_consent") is not True:
            raise ValueError("Explicit recording consent required")
        if data.get("captions") is not True:
            raise ValueError("Meeting recording requires subtitles")
        profile = data.get("historyProfile")
        if not isinstance(profile, str) or not 1 <= len(profile) <= 128 or not all(c.isalnum() or c in "_-" for c in profile):
            raise ValueError("Select the encrypted history keyring profile")
        retention = data.get("recordRetention", 30)
        if not isinstance(retention, int) or isinstance(retention, bool) or not 1 <= retention <= 365:
            raise ValueError("Recording retention must be 1-365 days")
        self.recorder = HistoryStore(default_db(), unlock_passphrase(profile=profile))
        self.record_segments = []
        self.record_meta = (data.get("mine"), data.get("theirs"), retention)
        self.record_started = datetime.now(timezone.utc)

    def finalize_recording(self):
        if self.recorder is None:
            return
        source, target, retention = self.record_meta
        try:
            session_id = self.recorder.add_session(source, target, self.record_segments,
                                                   retention_days=retention, started=self.record_started)
            self.append("log", text=f"Meeting #{session_id} saved encrypted ({retention}-day retention).")
        except Exception:
            self.append("log", text="Meeting recording could not be saved; check history enrollment and disk space.")
        finally:
            try:
                self.recorder.close()
            except Exception:
                pass
            self.recorder = None
            self.record_segments = []

    def start(self, action, data):
        cmd = build_command(action, data)
        preset = data.get("preset", "balanced")
        if preset not in PRESETS:
            raise ValueError("Invalid performance preset")
        env = dict(os.environ, VOXBRIDGE_PRESET=preset)
        with self.lock:
            if self.child is not None:
                raise ValueError("Stop the current operation first")
            if action == "start" and data.get("record"):
                self.prepare_recording(data)
            self.mobile_id = secrets.token_urlsafe(16)
            self.microphone_muted = False
            self.microphone_pending = None
            self.microphone_ack.clear()
            env.pop("VOXBRIDGE_SESSION_CONTROL", None)
            if action == "start":
                env["VOXBRIDGE_SESSION_CONTROL"] = "1"
            self.mobile_route = dict(enabled=data.get("captions") is True,
                                     mine=data.get("mine"), theirs=data.get("theirs"),
                                     listen=data.get("sessionMode") == "listen")
            self.events.clear()
            self.call_routes = None
            self.levels = None
            self.last_contact = time.monotonic()
            try:
                if action != "hex" and any(key in data for key in ("translation", "voice", "asrEs", "asrEn")):
                    snapshot = compose(ROOT, CONFIGS, data)
                    if snapshot.get("profile") == "hybrid" and data.get("cloud") is not True:
                        raise ValueError("Explicit cloud permission required")
                    override = {field: value for field, value in
                                (preferences(ROOT, CONFIGS).get("cloud") or {}).items() if field in CLOUD_FIELDS}
                    if override:
                        if not cloud_config_valid({**CLOUD_DEFAULTS, **override}):
                            raise ValueError("Cloud provider config invalid")
                        snapshot["cloud"] = {**snapshot.get("cloud", {}), **override}
                    with tempfile.NamedTemporaryFile(mode="w", dir=ROOT / "configs", suffix=".session",
                                                     delete=False, encoding="utf-8") as file:
                        self.session_file = Path(file.name)
                        json.dump(snapshot, file)
                    cmd[cmd.index("--config") + 1] = str(self.session_file)
                self.child = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                              stdin=subprocess.PIPE if action == "start" else subprocess.DEVNULL,
                                              text=True, encoding="utf-8", errors="replace", bufsize=1,
                                              start_new_session=sys.platform != "win32",
                                              creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0)
            except (OSError, ValueError, TypeError):
                self.cleanup_profile()
                if self.recorder is not None:
                    self.recorder.close()
                    self.recorder = None
                raise
            self.status = "starting" if action == "start" else "working"
            self.operation = action
            self.session_mode = data.get("sessionMode","call") if action=="start" else "call"
            endpoint_keys = ("headphones",) if self.session_mode=="listen" else (("mic","headphones","call-speaker","send") if sys.platform in ("win32","darwin") else ("mic","headphones"))
            self.endpoints = ({key:data[key] for key in endpoint_keys} if action=="start" else {})
            self.started = time.monotonic()
            self.log("Operation started",code="session_start")
            reader = threading.Thread(target=self.read, args=(self.child,), daemon=True)
            reader.start()
            return reader

    def cleanup_profile(self):
        if self.session_file:
            try:
                self.session_file.unlink(missing_ok=True)
            except OSError:
                self.log("Could not remove temporary model configuration", "warning", "runtime")
            self.session_file = None

    def read(self, child):
        try:
            for line in child.stdout:
                line = line.strip()[:16000]
                if not line:continue
                with self.lock:
                    if line.startswith("ACTIVE") and self.status == "starting":
                        self.status = "active"
                    if line.startswith("VB_EVENT "):
                        try:
                            event = json.loads(line[9:])
                            if not isinstance(event,dict):
                                continue
                            if event.get("type") == "diagnostic":
                                code=event.get("code")
                                if isinstance(code,str) and code in ENGINE_DIAGNOSTICS:
                                    level,component,message=ENGINE_DIAGNOSTICS[code]
                                    extra={}
                                    if code=="engine_ready" and type(event.get("audio_streaming")) is bool:
                                        # Show the real synthesis path instead of implying
                                        # streaming where the provider only does one-shot.
                                        extra["audio_streaming"]=event["audio_streaming"]
                                        route=event.get("route")
                                        if isinstance(route,dict):
                                            extra["route"]={k:v for k,v in route.items() if isinstance(k,str) and isinstance(v,(str,bool))}
                                    self.log(message,level,component,code,**extra)
                                continue
                            if event.get("type") == "microphone":
                                if (type(event.get("muted")) is bool and type(event.get("id")) is int
                                        and self.microphone_pending == (event["id"], event["muted"])):
                                    self.microphone_muted = event["muted"]
                                    self.microphone_pending = None
                                    if self.microphone_muted and self.levels:
                                        self.levels[0] = 0
                                    self.microphone_ack.set()
                                continue
                            if event.get("type") == "levels":
                                peaks=event.get("peaks")
                                if isinstance(peaks,list) and len(peaks)==2 and all(type(p) is int and 0<=p<=32768 for p in peaks):
                                    self.levels=peaks
                                continue
                            if event.get("type") == "call_routes":
                                microphone,speaker=event.get("microphone"),event.get("speaker")
                                if (isinstance(speaker,str) and re.fullmatch(r"voxbridge_[0-9a-f]{32}_call_audio",speaker)
                                    and ((event.get("listen_only") is True and microphone is None)
                                         or (isinstance(microphone,str) and microphone==speaker.removesuffix("_call_audio")+"_microphone"))):
                                    self.call_routes={"microphone":microphone,"speaker":speaker,"listen_only":event.get("listen_only") is True}
                                continue
                            if event.get("type") == "caption" and event.get("channel") in (0, 1):
                                self.append("caption", channel=event["channel"], original=str(event["original"])[:4000],
                                            translated=str(event["translated"])[:4000], latency=event.get("latency_ms"))
                                if self.recorder is not None and len(self.record_segments) < 5000:
                                    self.record_segments.append({"channel": event["channel"],
                                                                 "original": str(event["original"])[:4000],
                                                                 "translated": str(event["translated"])[:4000],
                                                                 "time": datetime.now(timezone.utc).isoformat()})
                                continue
                            if event.get("type") == "caption_partial" and event.get("channel") in (0, 1):
                                # Transient preview of the phrase in progress; never
                                # recorded, exported, or announced to screen readers.
                                self.append("partial", channel=event["channel"], text=str(event["text"])[:4000],
                                           latency=event.get("latency_ms"))
                                continue
                            if event.get("type") == "metrics" and event.get("channel") in (0,1):
                                keys=("latency_ms","queue_ms","input_ms","output_ms","asr_ms","translation_ms","tts_ms","first_audio_ms","tts_first_ms","endpoint_ms","s2st_ms")
                                values={k:event[k] for k in keys if type(event.get(k)) in (int,float) and 0<=event[k]<=120000}
                                self.append("metrics",channel=event["channel"],**values)
                                continue
                            if event.get("type") == "dropped" and event.get("channel") in (0,1):
                                total=event.get("total")
                                # Throttled: report the first skipped phrase and then every 10th.
                                if type(total) is int and (total==1 or total%10==0):
                                    self.log("A phrase was skipped because speech backlog is full","warning","engine","phrase_dropped")
                                continue
                            if event.get("type") == "canceled":
                                self.log("Stale phrase canceled; session continues.","warning","engine","phrase_expired")
                                continue
                            if event.get("type") == "unavailable":
                                self.log("External provider temporarily unavailable; phrase skipped.","warning","engine","provider_unavailable")
                                continue
                        except (ValueError, KeyError, TypeError):
                            self.log("Invalid structured event", "warning", "runtime", "invalid_event")
                        # Never leak malformed structured events (potentially containing speech) into logs.
                        continue
                    if self.operation in ("file","hex"):
                        # These CLI operations can emit the user's complete transcription.
                        level,component,_=classify_log(line)
                        self.log(line,level,component if level in ("warning","error") else "result",sensitive=True)
                    else:
                        level,component,code=classify_log(line)
                        self.log(line,level,component,code)
        finally:
            child.stdout.close()
            if getattr(child, "stdin", None):
                child.stdin.close()
            code = child.wait()
            self.cleanup_profile()
            self.finalize_recording()
            with self.lock:
                self.restore_output(closing=True)
                self.child = None
                self.microphone_pending = None
                self.microphone_muted = False
                self.microphone_ack.set()
                self.started = None
                self.status = "idle" if code == 0 else "error"
                self.log(f"Operation finished (exit {code}). Audio capture off.",
                         "success" if code==0 else "error", code="session_finished", exit_code=code)

    def change_microphone(self, data):
        with self.lock:
            if (not isinstance(data, dict) or type(data.get("muted")) is not bool
                    or not self.mobile_id or data.get("session_id") != self.mobile_id
                    or self.status != "active" or self.operation != "start"
                    or self.session_mode != "call" or self.child is None
                    or self.child.poll() is not None or self.child.stdin is None):
                raise ValueError("La conversación ya no está disponible.")
            if self.microphone_pending is not None:
                raise ValueError("Espera a que se confirme el cambio de micrófono.")
            if data["muted"] == self.microphone_muted:
                return
            self.microphone_sequence += 1
            request_id = self.microphone_sequence
            self.microphone_pending = (request_id, data["muted"])
            self.microphone_ack.clear()
            try:
                self.child.stdin.write(json.dumps({"type": "microphone", "id": request_id,
                                                  "muted": data["muted"]}) + "\n")
                self.child.stdin.flush()
            except (OSError, ValueError):
                self.microphone_pending = None
                raise ValueError("No se pudo enviar el cambio de micrófono.")
        # The reader needs the session lock to publish the engine's acknowledgement.
        if not self.microphone_ack.wait(3):
            raise ValueError("El motor aún no confirmó el cambio. Si no responde, detén la sesión.")
        with self.lock:
            if (self.status != "active" or self.microphone_muted != data["muted"]
                    or self.mobile_id != data["session_id"]):
                raise ValueError("La conversación terminó antes de confirmar el micrófono.")

    def change_output(self, data):
        """Limit default changes to the authenticated session's own endpoints.

        Listen sessions steer only the default output; call sessions also steer
        the default input so the meeting app talks to VoxBridge. Every change is
        temporary and restored when the session ends.
        """
        with self.lock:
            route = self.call_routes or {}
            target = route.get("speaker")
            mic = route.get("microphone")
            listen = self.session_mode == "listen"
            shape_ok = ((listen and route.get("listen_only") is True)
                        or (self.session_mode == "call" and route.get("listen_only") is False and bool(mic)))
            if (self.status != "active" or self.operation != "start" or not shape_ok
                    or not target or self.child is None
                    or self.child.poll() is not None or not isinstance(data, dict)
                    or data.get("speaker") != target or type(data.get("enable")) is not bool
                    or (not listen and data.get("microphone") != mic)):
                raise ValueError("La sesión ya no está disponible.")
            if not data["enable"]:
                self.restore_output()
                return
            if data.get("consent") is not True:
                raise ValueError("Confirma el cambio de los dispositivos del sistema.")
            if self.moved_apps:
                raise ValueError("Devuelve primero la aplicación enrutada para cambiar los dispositivos del sistema.")
            if self.previous_output or self.previous_input:
                return
            try:
                out = system_output.controller()
            except system_output.OutputUnavailable as exc:
                raise ValueError(str(exc))
            if not listen and not out.supports_input:
                raise ValueError("Esta plataforma no puede cambiar el micrófono predeterminado; elige los dispositivos en tu app de llamadas.")
            previous = out.current()
            out.verify(previous)
            out.verify(target, virtual=True)
            previous_in = None
            if not listen:
                try:
                    previous_in = out.current_input()
                    out.verify_input(previous_in)
                    out.verify_input(mic, virtual=True)
                except system_output.OutputUnavailable as exc:
                    raise ValueError(str(exc))
            if out.current() != previous:
                raise ValueError("La salida ha cambiado. Vuelve a intentarlo.")
            self.previous_output = (target, previous)
            try:
                out.set_default(target)
                if out.current() != target:
                    raise ValueError("El sistema no confirmó el cambio de salida.")
                if not listen:
                    self.previous_input = (mic, previous_in)
                    out.set_default_input(mic)
                    if out.current_input() != mic:
                        raise ValueError("El sistema no confirmó el cambio de micrófono.")
            except (OSError, RuntimeError, subprocess.SubprocessError, ValueError):
                self.restore_output()
                raise
            self.log("VoxBridge recibe la salida y el micrófono predeterminados del sistema." if not listen
                     else "VoxBridge recibe la salida predeterminada del sistema.", code="default_output")

    def list_apps(self):
        try:
            out = system_output.controller()
            return out.apps() if out.supports_apps else []
        except system_output.OutputUnavailable:
            return []

    def change_apps(self, data):
        """Route only one application (the meeting client) through a call session."""
        with self.lock:
            route = self.call_routes or {}
            if (self.status != "active" or self.operation != "start" or self.session_mode != "call"
                    or route.get("listen_only") is not False or not route.get("microphone")
                    or self.child is None or self.child.poll() is not None or not isinstance(data, dict)
                    or data.get("speaker") != route.get("speaker") or data.get("microphone") != route.get("microphone")
                    or type(data.get("enable")) is not bool):
                raise ValueError("La sesión de llamada ya no está disponible.")
            if not data["enable"]:
                self.restore_output()
                return
            app = data.get("app")
            if data.get("consent") is not True:
                raise ValueError("Confirma el cambio de aplicación.")
            if not isinstance(app, str) or not 0 < len(app) <= 80:
                raise ValueError("Selecciona una aplicación.")
            if self.previous_output or self.previous_input:
                raise ValueError("Desactiva primero el cambio de dispositivos del sistema.")
            if self.moved_apps:
                self.restore_output()
            try:
                out = system_output.controller()
            except system_output.OutputUnavailable as exc:
                raise ValueError(str(exc))
            if not out.supports_apps:
                raise ValueError("Esta plataforma no puede enrutar una sola aplicación.")
            try:
                moved = out.move_app(app, route["speaker"], route["microphone"])
            except system_output.OutputUnavailable as exc:
                raise ValueError(str(exc))
            if not moved:
                raise ValueError("«" + app + "» no tiene audio abierto. Inicia la llamada o el audio en esa aplicación y vuelve a intentarlo.")
            self.moved_apps = moved
            self.routed_app = app
            self.log("VoxBridge recibe el audio de una sola aplicación; el resto del sistema no cambia.", code="default_output")

    def restore_output(self, closing=False):
        if not self.previous_output and not self.previous_input and not self.moved_apps:
            return
        try:
            out = system_output.controller()
            if self.moved_apps:
                out.restore_apps(self.moved_apps)
                self.moved_apps = []
                self.routed_app = ""
            steps = ((self.previous_output, out.current, out.verify, out.set_default, "la salida"),
                     (self.previous_input, getattr(out, "current_input", None), getattr(out, "verify_input", None),
                      getattr(out, "set_default_input", None), "el micrófono"))
            for pair, current, verify, setter, label in steps:
                if not pair:
                    continue
                target, previous = pair
                # A device the user changed meanwhile is respected, never overwritten.
                if current() == target:
                    verify(previous)
                    if current() == target:
                        setter(previous)
                        if current() != previous:
                            raise ValueError("El sistema no confirmó la restauración de " + label + ".")
            self.previous_output = None
            self.previous_input = None
            self.moved_apps = []
            self.routed_app = ""
            self.log("Finalizó el uso de VoxBridge como dispositivo predeterminado.", code="default_output_end")
        except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
            self.log("No se pudo restaurar el audio. Revisa la salida y el micrófono predeterminados del sistema.", "warning", code="default_output_error")
            if not closing:
                raise ValueError("Comprueba la salida y el micrófono anteriores en la configuración de sonido y vuelve a intentarlo.") from exc
            self.previous_output = None
            self.previous_input = None
            self.moved_apps = []
            self.routed_app = ""

    def stop(self):
        with self.lock:
            child = self.child
            if child is None or child.poll() is not None:
                return
            self.status = "stopping"
            self.restore_output(closing=True)
            self.log("Stop requested",code="stop_requested")
            try:
                child.send_signal(signal.CTRL_BREAK_EVENT if sys.platform == "win32" else signal.SIGINT)
            except OSError:
                pass
            def fallback():
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.terminate()
                    try:
                        child.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        child.kill()
            threading.Thread(target=fallback, daemon=True).start()

    def heartbeat(self):
        with self.lock:
            self.last_contact = time.monotonic()

    def watchdog(self):
        with self.lock:
            if self.child and self.operation == "start" and self.status != "stopping" and time.monotonic() - self.last_contact > 30:
                self.log("Studio disconnected for 30 seconds; stopping live audio.", "warning", code="watchdog")
                self.stop()

    def clear(self):
        with self.lock:
            self.events=deque((event for event in self.events if event["kind"] not in ("caption","partial")),maxlen=500)

    def clear_diagnostics(self):
        with self.lock:
            self.events=deque((event for event in self.events if event["kind"] in ("caption","partial")),maxlen=500)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.token = secrets.token_urlsafe(32)
        self.origin = f"http://127.0.0.1:{self.server_port}"
        self.started = datetime.now(timezone.utc)
        self.session = Session()
        self.speech_lock = threading.Lock()
        self.picker_lock = threading.Lock()
        self.model_job = {"state": "idle", "message": ""}
        self.closed_event = threading.Event()
        self.signaling_lock = threading.Lock()
        self.signaling_child = None
        self.signaling_thread = None
        self.signaling_meta = {}
        self.mobile_passes = {}
        self.pair_worker = None
        self.pair_view = {}
        self.shared_session = ""
        self.mobile_profile = ""
        self.mobile_profiles = []
        self.signaling_admin = ""
        self.signaling_errors = deque(maxlen=8)
        self.signaling_error = ""
        def monitor():
            while not self.closed_event.wait(1):
                self.session.watchdog()
                self.signaling_watchdog()
        threading.Thread(target=monitor, daemon=True).start()

    def manage_models(self, data):
        from scripts.install_models import COMPONENTS
        action = data.get("operation")
        component = data.get("component")
        preset = data.get("preset", "balanced")
        if preset not in PRESETS:
            raise ValueError("Perfil de rendimiento desconocido")
        if data.get("strict") and action in ("add", "clone-engine", "clone-model", "phoneme-engine", "phoneme-model"):
            raise ValueError("Las descargas requieren salir del aislamiento de red estricto")
        if action in ("add", "remove", "import") and component not in COMPONENTS:
            raise ValueError("Modelo desconocido")
        context = dict(operation=action, component=component)
        if action == "benchmark":
            selection = {k: data.get(k, "installed.example") for k in ("config", "translation", "voice")}
            selection.update({k: data[k] for k in ("asrEs", "asrEn") if data.get(k)})
            cfg = compose(ROOT, CONFIGS, selection)
            if (cfg.get("profile") != "local" or cfg.get("tts", {}).get("provider") != "piper"
                    or any(section.get("provider", "whisper") != "whisper"
                           for section in asr_sections(cfg).values())
                    or not {"es-en", "en-es"}.issubset(cfg.get("translation", {}))):
                raise ValueError("La prueba requiere Whisper, OPUS-MT y Piper locales en ambos idiomas.")
            if data.get("strict"):
                raise ValueError("La prueba no admite aislamiento de red estricto.")
            context.update(selection, preset=preset)
            cmd = child_command("scripts.model_smoke")
        elif action == "verify":
            cmd = child_command("scripts.install_models", "--verify")
        elif action == "clone-engine":
            if frozen():
                if clone_runtime_available():
                    raise ValueError("El instalador ya incluye el motor de clonación (NeuTTS); "
                                     "solo falta descargar el modelo abajo.")
                raise ValueError("El paquete instalado no incluye el runtime de clonación (NeuTTS). "
                                 "Sigue la instalación desde código fuente en docs/user-guide.md; "
                                 "el resto de modelos y voces sí funcionan aquí.")
            if data.get("consent") is not True:
                raise ValueError("Confirma la instalación del motor de clonación (NeuTTS)")
            req = ROOT / "locks/clone.txt"
            if not req.is_file():
                raise ValueError("Falta locks/clone.txt")
            cmd = child_command("scripts.install_clone")
        elif action == "clone-model":
            if frozen() and not clone_runtime_available():
                raise ValueError("El modelo de clonación necesita el runtime (NeuTTS), que el paquete "
                                 "instalado no incluye. Sigue la instalación desde código fuente "
                                 "en docs/user-guide.md.")
            if data.get("consent") is not True:
                raise ValueError("Confirma la descarga del modelo de clonación y su licencia")
            target = ROOT / "models" / "neutts"
            target.parent.mkdir(parents=True, exist_ok=True)
            # Explicit, user-initiated download into a local dir (no runtime auto-download).
            # A child module keeps working inside the frozen executable, which has
            # no interpreter for `python -c`.
            cmd = child_command("voxbridge.clone_download", "--target", str(target))
        elif action == "clone-remove":
            target = ROOT / "models" / "neutts"
            if target.is_symlink() or not target.is_dir():
                raise ValueError("El modelo de clonación no está instalado")
            code = (f"import shutil;shutil.rmtree({str(target)!r});"
                    "print('Verifying: modelo de clonación eliminado')")
            cmd = [sys.executable, "-c", code]
        elif action in ("phoneme-engine", "phoneme-model"):
            if frozen():
                raise ValueError("El paquete instalado no incluye las herramientas de conversión "
                                 "(torch, transformers, onnx). Sigue la instalación desde código "
                                 "fuente en docs/user-guide.md para crear el modelo fonético.")
            if data.get("consent") is not True:
                raise ValueError("Confirma la instalación de las herramientas o la descarga del modelo fonético")
            if action == "phoneme-engine":
                req = ROOT / "locks/phoneme.txt"
                if not req.is_file():
                    raise ValueError("Falta locks/phoneme.txt")
                cmd = [sys.executable, "-m", "pip", "install", "--require-hashes", "-r", str(req)]
            else:
                import importlib.util
                if any(importlib.util.find_spec(m) is None for m in ("torch", "transformers", "onnx")):
                    raise ValueError("Instala primero las herramientas de conversión (torch, transformers, onnx)")
                target = ROOT / "models" / "phoneme"
                if target.exists():
                    raise ValueError("Ya existe un modelo fonético en " + str(target))
                context["target"] = str(target)
                cmd = child_command("scripts.create_phoneme_model", "--destination", str(target), "--consent")
        elif action in ("add", "remove", "upgrade", "import"):
            cmd = child_command("scripts.install_models", "--component-action", action)
            if action != "upgrade":
                cmd.extend(["--component", component])
            if action == "import":
                folder = Path(data["source"]).expanduser()
                folder = (ROOT / folder).resolve()
                if not (folder / "manifest.json").is_file():
                    raise ValueError("Selecciona una carpeta con manifest.json")
                cmd.extend(["--source", str(folder)])
        else:
            raise ValueError("Operación desconocida")
        if not self.speech_lock.acquire(blocking=False):
            raise ValueError("Hay otra operación en curso")
        if self.session.child is not None:
            self.speech_lock.release()
            raise ValueError("Detén la sesión antes de modificar los modelos")
        self.model_job = dict(context, state="running", message="Preparando…")

        def run():
            snapshot = None
            try:
                if action == "benchmark":
                    with tempfile.NamedTemporaryFile(mode="w", dir=ROOT / "configs", suffix=".session",
                                                     delete=False, encoding="utf-8") as file:
                        snapshot = Path(file.name)
                        json.dump(cfg, file)
                    cmd.extend(["--config", str(snapshot)])
                env = dict(os.environ, VOXBRIDGE_PRESET=preset, PYTHONUNBUFFERED="1")
                with subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                      text=True, encoding="utf-8", errors="replace") as child:
                    last = ""
                    for line in child.stdout:
                        if line.startswith(("Downloading", "Converting", "Verifying", "Benchmark",
                                            "Collecting", "Installing", "Building")):
                            self.model_job = dict(context, state="running", message=line.strip()[:160])
                        elif action in ("clone-model", "phoneme-model") and "%|" in line:
                            percent = re.search(r"(\d{1,3})%\|", line)
                            if percent:
                                self.model_job = dict(context, state="running",
                                                      message=("Cargando pesos" if "Loading weights:" in line else "Descargando")
                                                      + f"… {percent.group(1)} %")
                        if line.startswith(("Install failed:", "Benchmark", "RuntimeError:", "ModuleNotFoundError:", "ERROR:")):
                            last = line.strip()[:240]
                    code = child.wait()
                if code or (action == "benchmark" and not last.startswith("Benchmark")):
                    self.model_job = dict(context, state="error", message=last or "Falló la operación. Revisa las dependencias y los modelos.")
                else:
                    self.model_job = dict(context, state="done", message=last if action == "benchmark" else "Operación completada")
            except Exception:
                self.model_job = dict(context, state="error", message="No se pudo ejecutar el gestor de modelos")
            finally:
                try:
                    if snapshot:
                        snapshot.unlink(missing_ok=True)
                finally:
                    self.speech_lock.release()
        threading.Thread(target=run, daemon=True).start()

    def _remove_signaling_token(self):
        try:
            (ROOT / SIGNALING_TOKEN).unlink(missing_ok=True)
        except OSError:
            pass

    def _drain_signaling(self, child):
        """Keep the tail of the child's stderr for a visible failure reason."""
        try:
            for line in child.stderr:
                line = line.strip()
                if line:
                    self.signaling_errors.append(line[:200])
        except Exception:  # The pipe disappears with the child; diagnostics only.
            pass

    def _reap_signaling(self):
        """Record a self-exited signaling child and drop its admin token.
        The caller must hold signaling_lock."""
        child = self.signaling_child
        if child is None or child.poll() is None:
            return
        if self.signaling_thread is not None and self.signaling_thread.is_alive():
            self.signaling_thread.join(timeout=1)
        error = "; ".join(self.signaling_errors)[-400:] or \
            f"El proceso terminó con código {child.returncode}."
        self.signaling_child = None
        self.signaling_meta = {}
        self.signaling_admin = ""
        self.signaling_error = error
        self._remove_signaling_token()

    def signaling_watchdog(self):
        with self.signaling_lock:
            self._reap_signaling()

    def signaling_status(self):
        with self.signaling_lock:
            self._reap_signaling()
            running = self.signaling_child is not None
            result = {"installed": signaling_installed(), "running": running,
                      "error": None if running else (self.signaling_error or None),
                      "lanIp": lan_ip()}
            result.update(self.signaling_meta)
            self.mobile_passes = {k:v for k,v in self.mobile_passes.items()
                                  if running and v["until"] > time.monotonic()}
            result["passes"] = [{"id":k,"kind":v["kind"],"expires":v["expires"]}
                                for k,v in self.mobile_passes.items()]
        return result

    def start_signaling(self, data):
        if not isinstance(data, dict):
            raise ValueError("Solicitud no válida")
        if not signaling_installed():
            raise ValueError("El servidor de llamadas requiere el paquete opcional de señalización. "
                             "Instálalo con: python -m pip install --require-hashes -r locks/signaling.txt")
        port = data.get("port", 9443)
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Puerto inválido: usa un entero entre 1 y 65535")
        bind = data.get("bind") or "127.0.0.1"
        if not isinstance(bind, str) or len(bind) > 45:
            raise ValueError("Dirección de escucha no válida")
        try:
            address = ipaddress.ip_address(bind)
        except ValueError:
            raise ValueError("La dirección de escucha debe ser una IPv4 válida") from None
        cert, key = data.get("tlsCert"), data.get("tlsKey")
        if bool(cert) != bool(key):
            raise ValueError("El certificado y la clave TLS deben indicarse juntos")
        for value in (cert, key):
            if value and not Path(value).expanduser().is_file():
                raise ValueError("No se encuentra el archivo TLS indicado")
        ca = None
        if not address.is_loopback:
            if data.get("expose") is not True:
                raise ValueError("Autoriza explícitamente la exposición en la red local")
            if not (cert and key):
                if not certs_installed():
                    raise ValueError("Falta la biblioteca de certificados locales. "
                                     "Instálala desde la tarjeta de Servidor local (locks/cert.txt).")
                cert, key, ca = (str(path) for path in local_certificates(address))
        inference = data.get("inference") or ""
        microphone = data.get("meetingMic") is True
        cable = None
        if microphone and (not inference or address.is_loopback):
            raise ValueError("El micrófono móvil requiere acceso por red local y un perfil local")
        if microphone and sys.platform in ("win32", "darwin"):
            cable = next((d for d in list_devices()["sinks"] if str(d["id"]) == data.get("meetingOutput")
                          and d["name"] == data.get("meetingLabel")
                          and re.search(r"blackhole|vb.audio|cable input|voicemeeter|loopback|virtual cable",
                                        d["name"], re.I)), None)
            if not cable:
                raise ValueError("Selecciona una salida de cable virtual disponible y vuelve a intentarlo")
        extra = data.get("extraProfile") or ""
        if extra and (not inference or extra == inference or address.is_loopback):
            raise ValueError("Selecciona dos perfiles locales distintos y activa la red local")
        profiles = []
        for name in (inference, extra):
            if not name:
                continue
            problem = mobile_profile_problem(ROOT, CONFIGS, name)
            if problem:
                raise ValueError(problem)
            cfg, _ = load_config(ROOT / CONFIGS[name])
            tts = cfg.get("tts") or {}
            voices = [f"{lang.upper()} · {Path(value).stem}" for lang, value in
                      (tts.get("voices") or {}).items() if isinstance(value, str) and lang in ("en","es")]
            profiles.append(" · ".join([name, str(tts.get("provider", "")), *voices]))
        with self.signaling_lock:
            if self.signaling_child is not None and self.signaling_child.poll() is None:
                raise ValueError("El servidor de llamadas ya está en ejecución")
            self.mobile_passes.clear()
            self.pair_worker = None
            self.pair_view = {}
            self.shared_session = ""
            self.mobile_profiles = profiles
            self.mobile_profile = profiles[0] if profiles else ""
            self._remove_signaling_token()
            token_path = ROOT / SIGNALING_TOKEN
            token = secrets.token_urlsafe(48)
            fd = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as token_file:
                token_file.write(token)
            os.chmod(token_path, 0o600)
            cmd = child_command("voxbridge.signaling", "--bind", str(address),
                                "--port", str(port), "--admin-token-file", str(token_path))
            if cert:
                cmd += ["--tls-cert", cert, "--tls-key", key]
            if ca:
                cmd += ["--ca-pem", ca]
            if inference:
                cmd += ["--inference-config", str(ROOT / CONFIGS[inference])]
            if extra:
                cmd += ["--extra-profile", str(ROOT / CONFIGS[extra])]
            if inference and data.get("discover") is True and not address.is_loopback:
                cmd.append("--discover")
            if microphone:
                cmd.append("--meeting-mic")
                if cable:
                    cmd += ["--meeting-output", str(cable["id"]), cable["name"]]
            self.signaling_errors.clear()
            self.signaling_error = ""
            child = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE, text=True)
            self.signaling_thread = threading.Thread(target=self._drain_signaling,
                                                     args=(child,), daemon=True)
            self.signaling_thread.start()
            self.signaling_child = child
            self.signaling_admin = token
            scheme = "https" if cert else "http"
            origin = f"{scheme}://{address}:{port}"
            self.signaling_meta = {"port": port, "bind": str(address), "origin": origin,
                                   "meetingMic": microphone, "inference": inference,
                                   "mobileAccess": bool(inference and not address.is_loopback),
                                   "caUrl": origin + "/ca.crt" if ca else None,
                                   "url": f"{origin}/mobile/", "ready": False}
            threading.Thread(target=self._probe_signaling, args=(child,), daemon=True).start()
        return self.signaling_status()

    def _probe_signaling(self, child):
        """Flip ready once the spawned server actually answers.

        Model loading (especially voice cloning) can take minutes before the socket
        exists; until then phones cannot be paired and the UI must not offer
        actions the server cannot serve yet.
        """
        with self.signaling_lock:
            meta = self.signaling_meta
            if not meta or self.signaling_child is not child:
                return
            bind, port = meta["bind"], meta["port"]
        ca = ROOT / "certs/local-ca.pem" if meta.get("caUrl") else None
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            with self.signaling_lock:
                if self.signaling_child is not child or child.poll() is not None:
                    return  # _reap_signaling surfaces the failure instead
            try:
                if ca:
                    context = ssl.create_default_context(cafile=str(ca))
                    conn = http.client.HTTPSConnection(bind, port, timeout=3, context=context)
                else:
                    conn = http.client.HTTPConnection(bind, port, timeout=3)
                try:
                    conn.request("GET", "/mobile/")
                    response = conn.getresponse()
                    response.read(256)
                    ok = response.status == 200
                finally:
                    conn.close()
            except (OSError, http.client.HTTPException):
                ok = False
            if ok:
                with self.signaling_lock:
                    if self.signaling_child is child:
                        self.signaling_meta["ready"] = True
                return
            time.sleep(1)

    def stop_signaling(self):
        with self.signaling_lock:
            child = self.signaling_child
            self.signaling_child = None
            self.signaling_meta = {}
            self.signaling_admin = ""
        if child is None:
            raise ValueError("El servidor de llamadas no está en ejecución")
        child.terminate()
        deadline = time.monotonic() + 3
        while child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        if child.poll() is None:
            try:
                child.kill()
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        self._remove_signaling_token()
        return self.signaling_status()

    def shutdown_signaling(self):
        with self.signaling_lock:
            child = self.signaling_child
            self.signaling_child = None
            self.signaling_meta = {}
            self.signaling_admin = ""
        self._remove_signaling_token()
        if child is not None and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()

    def _sync_devices(self):
        # The Studio WebView may throttle timers while a meeting is in front.
        # Keep this worker separate from the desktop audio watchdog.
        while not self.closed_event.wait(0.8):
            with self.signaling_lock:
                if self.pair_worker is not threading.current_thread() or not self.signaling_admin:
                    return
            try:
                view = self.pair({"op": "sync"}, background=True)
            except ValueError:
                view = {"error": "No se pudo actualizar la lista de móviles."}
            with self.signaling_lock:
                if self.pair_worker is not threading.current_thread():
                    return
                self.pair_view = view
                if not view.get("error") and not view.get("invited") and not view.get("devices"):
                    self.pair_worker = None
                    return

    def pair(self, data, background=False):
        op = data.get("op")
        if op not in ("sync", "invite", "approve", "cancel", "revoke", "renew"):
            raise ValueError("Operación de vinculación desconocida")
        with self.signaling_lock:
            self._reap_signaling()
            meta, admin = self.signaling_meta, self.signaling_admin
            if not admin or not meta.get("mobileAccess"):
                raise ValueError("Activa un perfil local y el acceso por red")
            if not meta.get("ready"):
                if op == "sync" and not background:
                    # Keep the cached view untouched; the UI polls again soon.
                    return {"devices": [], "active": "", "invited": False}
                # Background sync fails so the worker retries until ready.
                raise ValueError("El servidor móvil todavía está iniciando los modelos "
                                 "locales; espera unos segundos e inténtalo de nuevo")
            if op == "sync":
                if background and self.pair_worker is not threading.current_thread():
                    raise ValueError("El servidor ha cambiado")
                if not background:
                    if self.pair_view.get("error"):
                        raise ValueError(self.pair_view["error"])
                    return self.pair_view or {"devices": [], "active": "", "invited": False}
            profile = self.mobile_profile
            profiles = self.mobile_profiles or [profile]
            share = self.shared_session
        with self.session.lock:
            session = self.session.mobile_id if self.session.status == "active" else ""
            if op == "approve" and data.get("session") != session:
                raise ValueError("La sesión ha cambiado. Revisa los permisos de nuevo.")
            route = self.session.mobile_route
            if op == "approve" and "captions" in (data.get("scopes") or []) and not route.get("enabled"):
                raise ValueError("Activa los subtítulos al iniciar la sesión")
            payload = dict(id=data.get("id", ""), scopes=data.get("scopes"), profile=profile,
                           profiles=profiles, route=route, sequence=self.session.sequence,
                           session=session, captions=[], ttl=data.get("ttl"))
            if op == "sync" and session and session == share and route.get("enabled"):
                latest = {}
                lines = []
                for event in self.session.events:
                    if event["kind"] not in ("caption", "partial"):
                        continue
                    channel = event["channel"]
                    latest[channel] = event
                    if event["kind"] == "caption":
                        lines.append(event)
                lines = lines[-8:] + [e for e in latest.values() if e["kind"] == "partial"]
                for e in sorted(lines, key=lambda row: row["id"]):
                    payload["captions"].append(dict(id=e["id"], channel=e["channel"], time=e["time"],
                        partial=e["kind"] == "partial", original=e.get("original", e.get("text", "")),
                        translated=e.get("translated", "")))
        ca = ROOT / "certs/local-ca.pem" if meta.get("caUrl") else None
        try:
            context = ssl.create_default_context(cafile=str(ca) if ca else None)
            conn = http.client.HTTPSConnection(meta["bind"], meta["port"], timeout=4, context=context)
            try:
                conn.request("POST", "/pair/" + op, json.dumps(payload, ensure_ascii=False).encode(),
                             {"Authorization":"Bearer " + admin, "Content-Type":"application/json"})
                response = conn.getresponse()
                if response.status != 200:
                    raise ValueError("Solicitud caducada o permisos no disponibles")
                result = json.loads(response.read(16384))
            finally:
                conn.close()
        except (OSError, http.client.HTTPException, json.JSONDecodeError):
            raise ValueError("No se pudo contactar con el servidor móvil por HTTPS") from None
        with self.signaling_lock:
            if admin != self.signaling_admin:
                raise ValueError("El servidor ha cambiado")
            if op == "invite":
                # Replace a worker that may be publishing a final empty snapshot.
                self.pair_worker = threading.Thread(target=self._sync_devices, daemon=True)
                self.pair_worker.start()
            if op == "sync":
                if self.pair_worker is not threading.current_thread():
                    raise ValueError("El servidor ha cambiado")
                self.shared_session = session if result.get("share") else ""
        if op == "invite":
            try:
                import segno
            except ImportError:
                raise ValueError("Actualiza las dependencias de locks/signaling.txt") from None
            url = meta["origin"] + "/mobile/listen.html#pair=" + result["token"]
            return dict(url=url, qr=segno.make_qr(url).png_data_uri(scale=5))
        if op == "sync" and session and result.get("stop"):
            with self.session.lock:
                if session == self.session.mobile_id and self.session.status == "active":
                    self.session.stop()
        return result

    def mobile_pass(self, data, revoke=False):
        """Exchange a Studio action for a scoped pass. Never return the admin token."""
        if not isinstance(data, dict) or data.get("consent") is not True:
            raise ValueError("Confirma la operación del pase")
        with self.signaling_lock:
            self._reap_signaling()
            meta = self.signaling_meta
            admin = self.signaling_admin
            if not admin or not meta.get("mobileAccess"):
                raise ValueError("Inicia el servidor en la red local con un perfil de traducción")
            if not meta.get("ready"):
                raise ValueError("El servidor móvil todavía está iniciando los modelos "
                                 "locales; espera unos segundos e inténtalo de nuevo")
            if revoke:
                identifier = data.get("id")
                if not isinstance(identifier, str) or identifier not in self.mobile_passes:
                    raise ValueError("Pase desconocido o caducado")
                path = "/rooms/" + identifier
            else:
                kind = data.get("kind")
                if kind not in ("listener","mic") or (kind == "mic" and not meta.get("meetingMic")):
                    raise ValueError("El servidor no admite este tipo de pase")
                path = "/listeners" if kind == "listener" else "/meeting-mics"
            ca = ROOT / "certs/local-ca.pem" if meta.get("caUrl") else None
            try:
                context = ssl.create_default_context(cafile=str(ca) if ca else None)
                conn = http.client.HTTPSConnection(meta["bind"], meta["port"], timeout=8, context=context)
                try:
                    conn.request("DELETE" if revoke else "POST", path,
                                 headers={"Authorization":"Bearer " + admin})
                    response = conn.getresponse()
                    if response.status != (200 if revoke else 201):
                        raise ValueError("El servidor rechazó la operación del pase")
                    result = json.loads(response.read(16384))
                finally:
                    conn.close()
            except (OSError, http.client.HTTPException, json.JSONDecodeError):
                raise ValueError("Comprueba que el servidor esté listo y su certificado sea válido") from None
            if not isinstance(result, dict):
                raise ValueError("Respuesta de pase no válida")
            if revoke:
                if result.get("closed") is not True:
                    raise ValueError("No se pudo confirmar la revocación")
                self.mobile_passes.pop(identifier)
                return {"revoked": True}
            identifier = result.get("room")
            credentials = result.get("credentials")
            secret = credentials.get(kind) if isinstance(credentials, dict) else None
            ttl = result.get("expires_in")
            if (not isinstance(identifier, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{32}", identifier)
                    or not isinstance(secret, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{43}",secret)
                    or type(ttl) is not int or not 1 <= ttl <= 1200):
                raise ValueError("Respuesta de pase no válida")
            expires = int(time.time()) + ttl
            self.mobile_passes[identifier] = dict(kind=kind, until=time.monotonic()+ttl, expires=expires)
            return {"id":identifier,"pass":identifier+"."+secret,"expires":expires}

    def create_room(self):
        """Create a call room on the running signaling server (UI-only flow)."""
        with self.signaling_lock:
            child = self.signaling_child
            meta = dict(self.signaling_meta)
            admin = self.signaling_admin
            if child is None or child.poll() is not None or not admin:
                raise ValueError("El servidor de llamadas no está en ejecución")
            if not meta.get("ready"):
                raise ValueError("El servidor móvil todavía está iniciando los modelos "
                                 "locales; espera unos segundos e inténtalo de nuevo")
        import urllib.error
        import urllib.request
        request = urllib.request.Request(meta["origin"] + "/rooms", method="POST",
                                         headers={"Authorization": "Bearer " + admin})
        # The child needs a few seconds to import and bind after start.
        deadline = time.monotonic() + 10
        raw = None
        tls = ssl.create_default_context(cafile=str(ROOT / "certs/local-ca.pem")) if meta.get("caUrl") else None
        while raw is None:
            try:
                with urllib.request.urlopen(request, timeout=10, context=tls) as response:
                    raw = response.read(16384)
            except urllib.error.HTTPError as exc:
                raise ValueError("El servidor de llamadas rechazó la creación de la sala (HTTP %s)." % exc.code) from exc
            except OSError:
                if time.monotonic() >= deadline:
                    raise ValueError("No se pudo crear la sala. Comprueba que el servidor de llamadas "
                                     "siga en ejecución y que su certificado TLS sea válido.") from None
                time.sleep(0.5)
        try:
            data = json.loads(raw)
        except ValueError:
            raise ValueError("El servidor de llamadas devolvió una respuesta no válida") from None
        credentials = data.get("credentials") or {}
        if not data.get("room") or not credentials.get("caller") or not credentials.get("callee"):
            raise ValueError("El servidor devolvió una sala incompleta")
        return {"room": data["room"], "expires_in": data.get("expires_in", 1200),
                "caller": credentials["caller"], "callee": credentials["callee"]}

    def _install_lock(self, data, lock_name, consent_message):
        if data.get("consent") is not True:
            raise ValueError(consent_message)
        req = ROOT / lock_name
        if not req.is_file():
            raise ValueError("Falta " + lock_name)
        cmd = [sys.executable, "-m", "pip", "install", "--require-hashes", "-r", str(req)]
        try:
            result = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, timeout=600)
        except subprocess.TimeoutExpired:
            raise ValueError("La instalación tardó demasiado; revisa la conexión.") from None
        if result.returncode:
            raise ValueError("La instalación falló: " + (result.stdout or "")[-300:].strip())

    def install_signaling(self, data):
        self._install_lock(data, "locks/signaling.txt",
                           "Confirma la instalación del paquete de señalización")
        return self.signaling_status()

    def install_cert_library(self, data):
        self._install_lock(data, "locks/cert.txt",
                           "Confirma la instalación de la biblioteca de certificados locales")
        return {"installed": certs_installed()}

    def server_close(self):
        self.closed_event.set()
        self.shutdown_signaling()
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass
    def reply(self, status, content, mime="application/json"):
        if mime == "application/json":
            content = json.dumps(content, ensure_ascii=False).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; media-src blob:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(content)
        except (BrokenPipeError, ConnectionResetError):
            # The client went away mid-response; there is nothing left to send.
            pass
    def host_ok(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"
    def authorized(self):
        return self.host_ok() and hmac.compare_digest(self.headers.get("X-VoxBridge-Token", "").encode(), self.server.token.encode())
    def do_GET(self):
        if not self.host_ok():
            return self.reply(403, {"error": "Forbidden"})
        assets = {"/": ("index.html", "text/html; charset=utf-8"), "/app.css": ("app.css", "text/css"), "/app.js": ("app.js", "text/javascript"), "/i18n.js": ("i18n.js", "text/javascript"), "/path-picker.js": ("path-picker.js", "text/javascript"), "/favicon.svg": ("favicon.svg", "image/svg+xml")}
        if self.path in assets:
            name, mime = assets[self.path]
            return self.reply(200, (ASSETS / name).read_bytes(), mime)
        if not self.authorized():
            return self.reply(403, {"error": "Forbidden"})
        try:
            if self.path == "/api/status":
                self.server.session.heartbeat()
                return self.reply(200, self.server.session.snapshot())
            if self.path == "/api/server":
                return self.reply(200, {"origin": self.server.origin, "port": self.server.server_port,
                                        "scope": "loopback",
                                        "started": self.server.started.isoformat(timespec="seconds"),
                                        "signaling": self.server.signaling_status()})
            if self.path == "/api/model-job":
                return self.reply(200, self.server.model_job)
            if self.path == "/api/hex-status":
                return self.reply(200, {"cli": hex_cli_path() is not None})
            if self.path == "/api/hex-models":
                return self.reply(200, {"models": hex_catalog()})
            if self.path == "/api/clone-status":
                from .model_studio import clone_status
                return self.reply(200, clone_status(ROOT))
            if self.path == "/api/signaling-ca":
                ca_path = ROOT / "certs" / "local-ca.pem"
                if not ca_path.is_file():
                    return self.reply(404, {"error": "El certificado local se crea al iniciar el servidor"})
                return self.reply(200, {"pem": ca_path.read_text(encoding="utf-8")})
            if self.path == "/api/signaling-ca-qr":
                ca_path = ROOT / "certs" / "local-ca.pem"
                if not ca_path.is_file():
                    return self.reply(404, {"error": "El certificado local se crea al iniciar el servidor"})
                try:
                    import segno
                except ImportError:
                    return self.reply(500, {"error": "Actualiza las dependencias de locks/signaling.txt"})
                # Level M keeps the code scannable from a screen; L is the
                # capacity fallback for a larger certificate. The PEM is public
                # by definition — same data as /api/signaling-ca, no key here.
                pem = ca_path.read_text(encoding="utf-8")
                qr = None
                for level in ("M", "L"):
                    try:
                        qr = segno.make_qr(pem, error=level)
                        break
                    except Exception:
                        continue
                if qr is None:
                    return self.reply(500, {"error": "El certificado no cabe en un código QR; copia el certificado y transfiérelo como archivo"})
                return self.reply(200, {"qr": qr.png_data_uri(scale=5)})
            if self.path == "/api/history-location":
                return self.reply(200, {"path": str(default_db())})
            if self.path == "/api/info":
                from .model_studio import clone_profiles, phoneme_status, server_profiles, voice_samples
                return self.reply(200, {"profileBenchmark": True, "version": app_version(), "platform": sys.platform, "live": LIVE_SUPPORTED, "frozen": frozen(), "cloneRuntime": clone_runtime_available(), "system_output": system_output.capability(), "backend": ("jack" if jack_opt_in() else BACKENDS.get(sys.platform, "unknown")), "preferences": preferences(ROOT, CONFIGS), "models": inventory(ROOT, CONFIGS), "modelsDir": str(ROOT / "models"), "practiceVoices": practice_voices(ROOT, CONFIGS, sys.platform), "bundle": bundle_info(ROOT), "configs": sorted(CONFIGS), "mobile_configs": mobile_configs(ROOT, CONFIGS), "cloneProfiles": clone_profiles(ROOT), "serverProfiles": server_profiles(ROOT), "voiceSamples": voice_samples(ROOT), "phoneme": phoneme_status(ROOT), "cloud_configs": [name for name, path in CONFIGS.items() if load_config(ROOT / path)[0].get("profile") == "hybrid"]})
            if self.path == "/api/audio-apps":
                return self.reply(200, {"apps": self.server.session.list_apps()})
            if self.path == "/api/devices":
                return self.reply(200, list_devices())
            if self.path == "/api/cloud-config":
                return self.reply(200, cloud_state())
            self.reply(404, {"error": "Not found"})
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
            self.reply(400, {"error": str(exc)})
    def translate_upload(self, length):
        """Keep both paths private to this request. Return only the generated WAV."""
        if not 0 < length <= 64 * 1024**2:
            raise ValueError("Selecciona un archivo de hasta 64 MiB.")
        from urllib.parse import unquote
        options = self.headers.get("X-VoxBridge-Options", "")
        if len(options) > 8192:
            raise ValueError("Configuración demasiado larga.")
        data = json.loads(unquote(options))
        if not isinstance(data, dict):
            raise ValueError("Configuración de archivo no válida.")
        with tempfile.TemporaryDirectory(prefix="voxbridge-") as directory:
            src = Path(directory) / "original.audio"
            dst = Path(directory) / "translated.wav"
            with src.open("xb") as target:
                remaining = length
                while remaining:
                    chunk = self.rfile.read(min(remaining, 65536))
                    if not chunk:
                        raise ValueError("La carga del audio quedó incompleta.")
                    target.write(chunk)
                    remaining -= len(chunk)
            data.update(input=str(src), output=str(dst))
            if not self.server.speech_lock.acquire(blocking=False):
                raise ValueError("Hay otra operación en curso.")
            try:
                session = self.server.session
                reader = session.start("file", data)
                reader.join(timeout=600)
                if reader.is_alive():
                    session.stop()
                    reader.join()
                    raise ValueError("La traducción superó el tiempo de espera.")
                if session.status != "idle" or not dst.is_file():
                    raise ValueError("No se generó audio. Revisa la duración, la voz y el diagnóstico.")
                if not 44 < dst.stat().st_size <= 2_000_000:
                    raise ValueError("Tamaño de salida WAV no válido.")
                audio = dst.read_bytes()
                if audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
                    raise ValueError("El resultado no es un WAV válido.")
            finally:
                self.server.speech_lock.release()
        return audio

    def do_POST(self):
        upload = self.path in ("/api/translate-file", "/api/clone-sample")
        mime = "application/octet-stream" if upload else "application/json"
        if not self.authorized() or self.headers.get("Origin") != self.server.origin or self.headers.get("Content-Type") != mime:
            return self.reply(403, {"error": "Forbidden"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if self.path == "/api/clone-sample":
                from .model_studio import CLONE_SAMPLE_LIMITS, save_clone_sample
                if not 0 < length <= CLONE_SAMPLE_LIMITS["max_bytes"]:
                    raise ValueError("La grabación debe pesar hasta 16 MiB")
                return self.reply(200, save_clone_sample(ROOT, self.rfile.read(length)))
            if upload:
                return self.reply(200, self.translate_upload(length), "audio/wav")
            if not 0 < length <= 16384:
                raise ValueError("Invalid request size")
            data = json.loads(self.rfile.read(length))
            action = self.path.removeprefix("/api/")
            if self.path == "/api/pick-path":
                if not isinstance(data, dict) or set(data) != {"kind"}:
                    raise ValueError("Solicitud de selección no válida.")
                if not self.server.picker_lock.acquire(blocking=False):
                    return self.reply(409, {"error": "Ya hay un selector abierto en el equipo."})
                try:
                    path = pick_path(data["kind"])
                finally:
                    self.server.picker_lock.release()
                return self.reply(200, {"path": path})
            if action == "manage-models":
                self.server.manage_models(data)
                return self.reply(200, self.server.model_job)
            if action == "clone-profile":
                from .model_studio import create_clone_profile
                result = create_clone_profile(ROOT, data)
                global CONFIGS
                CONFIGS = {p.stem: str(p.relative_to(ROOT)) for p in (ROOT / "configs").glob("*.json")}
                return self.reply(200, result)
            if action == "clone-profile-delete":
                from .model_studio import delete_clone_profile
                result = delete_clone_profile(ROOT, data.get("profile"))
                CONFIGS = {p.stem: str(p.relative_to(ROOT)) for p in (ROOT / "configs").glob("*.json")}
                return self.reply(200, result)
            if action in ("server-profile", "server-profile-delete"):
                from .model_studio import save_server_profile, delete_server_profile
                result = (save_server_profile(ROOT, data) if action == "server-profile"
                          else delete_server_profile(ROOT, data.get("profile")))
                CONFIGS = {p.stem: str(p.relative_to(ROOT)) for p in (ROOT / "configs").glob("*.json")}
                return self.reply(200, result)
            if action == "cloud-test":
                test_cloud_connection(data)
                return self.reply(200, {"ok": True})
            if action == "preferences":
                return self.reply(200, preferences(ROOT, CONFIGS, data))
            if action == "signaling-start":
                return self.reply(200, self.server.start_signaling(data))
            if action == "signaling-stop":
                return self.reply(200, self.server.stop_signaling())
            if action == "pair":
                return self.reply(200, self.server.pair(data))
            if action in ("mobile-pass","mobile-revoke"):
                return self.reply(200, self.server.mobile_pass(data, revoke=action == "mobile-revoke"))
            if action == "signaling-room":
                return self.reply(200, self.server.create_room())
            if action == "signaling-install":
                return self.reply(200, self.server.install_signaling(data))
            if action == "cert-install":
                return self.reply(200, self.server.install_cert_library(data))
            if action == "reveal-models":
                reveal_folder(ROOT / "models")
                return self.reply(200, {"ok": True})
            if action == "history-enroll":
                profile = data.get("profile")
                if not isinstance(profile, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", profile):
                    raise ValueError("Indica un nombre de perfil válido (letras, números, - o _).")
                from .history import enroll as enroll_history, default_db as history_db
                enroll_history(history_db(), profile)
                return self.reply(200, {"ok": True})
            if action in ("history-list", "history-get", "history-search",
                          "history-export", "history-delete"):
                return self.reply(200, history_action(action, data))
            if action in ("cloud-key", "cloud-key-remove"):
                from .voice_vault import trusted_keyring
                cfg = dict(CLOUD_DEFAULTS)
                cfg.update({field: value for field, value in
                            (preferences(ROOT, CONFIGS).get("cloud") or {}).items() if field in CLOUD_FIELDS})
                ring = trusted_keyring()
                if action == "cloud-key":
                    key = data.get("key")
                    if not isinstance(key, str) or not 1 <= len(key) <= 512 or any(ord(c) < 32 for c in key):
                        raise ValueError("Clave de API inválida: usa 1-512 caracteres sin saltos de línea")
                    ring.set_password(CLOUD_KEY_SERVICE, cloud_key_user(cfg), key)
                else:
                    ring.delete_password(CLOUD_KEY_SERVICE, cloud_key_user(cfg))
                return self.reply(200, cloud_state())
            if action == "assess":
                for key in ("model","reference","attempt"):
                    if not isinstance(data.get(key),str) or not data[key] or len(data[key])>4096:
                        raise ValueError("Choose local model and two recording paths")
                if not self.server.speech_lock.acquire(blocking=False):
                    raise ValueError("Speech task already running")
                try:
                    if self.server.session.child is not None:raise ValueError("Stop the running session first")
                    cmd=child_command("voxbridge.pronunciation","--model",str(Path(data["model"]).expanduser()),
                         "--reference",data["reference"],"--attempt",data["attempt"])
                    if data.get("strict"):
                        from .offline import isolate
                        cmd=isolate(cmd)
                    result=subprocess.run(cmd,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=180)
                    if result.returncode:
                        raise ValueError("Phoneme assessment failed: "+result.stderr.decode("utf-8",errors="replace")[:400])
                    return self.reply(200,json.loads(result.stdout))
                finally:
                    self.server.speech_lock.release()
            if action == "speak":
                config = data.get("config")
                if config not in CONFIGS or data.get("language") not in ("en", "es"):
                    raise ValueError("Select a local voice profile and language")
                cfg, _ = load_config(ROOT / CONFIGS[config])
                if cfg.get("profile", "local") != "local":
                    raise ValueError("Voice practice requires a local profile")
                text = text_limit(data.get("text"))
                if not self.server.speech_lock.acquire(blocking=False):
                    raise ValueError("Voice synthesis already running")
                try:
                    if self.server.session.child is not None:raise ValueError("Stop the running session first")
                    cmd=child_command("voxbridge.speech_preview",ROOT / CONFIGS[config],data["language"])
                    if data.get("strict"):
                        from .offline import isolate
                        cmd=isolate(cmd)
                    result = subprocess.run(cmd,
                                            input=text.encode("utf-8"), stdout=subprocess.PIPE,
                                            stderr=subprocess.PIPE, cwd=ROOT, timeout=90)
                    if result.returncode or not result.stdout.startswith(b"RIFF") or len(result.stdout) > 2_000_000:
                        raise ValueError(preview_failure(result.stderr, bool(data.get("strict"))))
                    return self.reply(200, result.stdout, "audio/wav")
                finally:
                    self.server.speech_lock.release()
            if action in ("start", "file", "hex"):
                if not self.server.speech_lock.acquire(blocking=False):
                    raise ValueError("Speech task already running")
                try:self.server.session.start(action, data)
                finally:self.server.speech_lock.release()
            elif action == "session-apps":
                self.server.session.change_apps(data)
            elif action == "session-output":
                self.server.session.change_output(data)
            elif action == "session-microphone":
                self.server.session.change_microphone(data)
            elif action == "stop":
                self.server.session.stop()
            elif action == "clear":
                self.server.session.clear()
            elif action == "clear-diagnostics":
                self.server.session.clear_diagnostics()
            else:
                return self.reply(404, {"error": "Not found"})
            self.reply(200, self.server.session.snapshot())
        except (ValueError, KeyError, TypeError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
            self.reply(400, {"error": str(exc)})


def open_interface(server, url, browser=False):
    """Show Studio in its own window, or in the browser when that is not possible.

    Closing the window stops the server; returns the window process, if any.
    """
    if browser or not desktop_window.available():
        webbrowser.open(url)
        return None
    window = subprocess.Popen(child_command("voxbridge.desktop_window"), stdin=subprocess.PIPE, text=True)

    def follow():
        try:
            window.stdin.write(url + "\n")
            window.stdin.close()
        except OSError:
            pass  # it already exited; the status below decides
        if window.wait() == 0:
            server.shutdown()
        else:
            webbrowser.open(url)

    threading.Thread(target=follow, daemon=True).start()
    return window


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", action="store_true", help="use the web browser instead of a window")
    parser.add_argument("--no-browser", action="store_true", help="serve only, open nothing")
    args = parser.parse_args()
    def stop(signum, frame):
        # kill or desktop shutdown must not orphan the live or signaling children.
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    initialize_data()
    server = Server()
    url = f"{server.origin}/#{server.token}"
    print(f"VoxBridge Studio: {url}", flush=True)
    window = None if args.no_browser else open_interface(server, url, args.browser)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if window and window.poll() is None:
            window.terminate()
        server.session.stop()
        with server.session.lock:
            child = server.session.child
        if child:
            try: child.wait(timeout=15)
            except subprocess.TimeoutExpired: child.kill()
        server.server_close()


if __name__ == "__main__":
    main()
