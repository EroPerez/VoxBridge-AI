"""Opt-in encrypted meeting history with retention and read-only export.

Recording is never automatic: a meeting is stored only when the caller passes
an explicit consent flag. Transcripts are sealed with AES-GCM (scrypt KDF,
same construction as the voice vault) before touching SQLite; only bounded
metadata stays readable so listings never expose transcript contents.
"""
import argparse
import json
import os
import secrets
import sqlite3
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .history_export import FORMATS, format_session
from .runtime import data_root

MAGIC = b"VBHIST01"
SERVICE = "VoxBridge meeting history"
MAX_SEGMENTS = 5000
MAX_TEXT = 4000
MAX_PASSPHRASE_FILE = 4096
RETENTION_DAYS = 30
MAX_SEARCH_TERM = 120
MAX_SEARCH_MATCHES = 50
SEARCH_CONTEXT = 40
SEARCH_EXCERPT = 160


def default_db():
    return data_root() / "history" / "meetings.sqlite"


def safe_text(value, limit=MAX_TEXT):
    if not isinstance(value, str):
        raise ValueError("Invalid transcript text")
    return "".join(c for c in value if c.isprintable() or c == " ")[:limit].strip()


def seal(payload, passphrase):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from .voice_vault import derive
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    header = MAGIC + salt + nonce
    return header + AESGCM(derive(passphrase, salt)).encrypt(nonce, payload, header)


def unseal(data, passphrase):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    from .voice_vault import derive
    if not isinstance(data, (bytes, bytearray)) or len(data) <= len(MAGIC) + 28 or not data.startswith(MAGIC):
        raise ValueError("Invalid meeting history vault")
    salt, nonce, header = data[8:24], data[24:36], data[:36]
    try:
        return AESGCM(derive(passphrase, salt)).decrypt(nonce, data[36:], header)
    except InvalidTag:
        raise ValueError("Meeting history authentication failed") from None


def unlock_passphrase(profile=None, file=None):
    if profile is not None and file is not None:
        raise ValueError("Choose one history key source")
    if profile is not None:
        from .voice_vault import trusted_keyring
        if not isinstance(profile, str) or not 1 <= len(profile) <= 128 or not all(c.isalnum() or c in "_-" for c in profile):
            raise ValueError("Invalid history profile identifier")
        secret = trusted_keyring().get_password(SERVICE, profile)
        if not secret:
            raise ValueError("History profile is locked; enroll first: python -m voxbridge.history enroll --keyring-profile " + profile)
        return secret
    if file is not None:
        path = Path(file).expanduser().resolve()
        if not path.is_file() or path.stat().st_size > MAX_PASSPHRASE_FILE:
            raise ValueError("Invalid history passphrase file")
        passphrase = path.read_text(encoding="utf-8").strip()
    else:
        raise ValueError("Select a keyring profile or passphrase file; enroll first: python -m voxbridge.history enroll --keyring-profile NAME")
    if not 12 <= len(passphrase) <= 256:
        raise ValueError("History passphrase must contain 12-256 characters")
    return passphrase


class HistoryStore:
    """SQLite-backed encrypted meeting store; transcripts only leave unlocked."""

    def __init__(self, path, passphrase=None, now=None):
        self.path = Path(path)
        self.passphrase = passphrase
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.lock = threading.RLock()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fresh = not self.path.exists()
        self.db = sqlite3.connect(str(self.path), check_same_thread=False)
        if fresh:
            os.chmod(self.path, 0o600)
        self.db.execute("CREATE TABLE IF NOT EXISTS sessions("
                        "id INTEGER PRIMARY KEY AUTOINCREMENT,"
                        "created_utc TEXT NOT NULL, ended_utc TEXT,"
                        "source TEXT NOT NULL, target TEXT NOT NULL,"
                        "segments INTEGER NOT NULL, expires_utc TEXT NOT NULL,"
                        "blob BLOB NOT NULL)")
        self.db.commit()
        self.prune()

    def close(self):
        with self.lock:
            self.db.close()

    def prune(self, now=None):
        cutoff = (now or self.now()).isoformat()
        with self.lock:
            cur = self.db.execute("DELETE FROM sessions WHERE expires_utc < ?", (cutoff,))
            self.db.commit()
            return cur.rowcount

    def _require_key(self):
        if not self.passphrase:
            raise ValueError("Meeting history is locked; unlock with a keyring profile or passphrase file")

    def add_session(self, source, target, segments, retention_days=RETENTION_DAYS, started=None, ended=None):
        self._require_key()
        if source not in ("en", "es") or target not in ("en", "es"):
            raise ValueError("Only en/es meetings are supported")
        if not isinstance(retention_days, int) or isinstance(retention_days, bool) or not 1 <= retention_days <= 365:
            raise ValueError("Retention must be 1-365 days")
        if not isinstance(segments, list) or len(segments) > MAX_SEGMENTS:
            raise ValueError("Too many transcript segments")
        clean = []
        for item in segments:
            if not isinstance(item, dict) or item.get("channel") not in (0, 1):
                raise ValueError("Invalid transcript segment")
            entry = {"channel": item["channel"],
                     "original": safe_text(item.get("original", "")),
                     "translated": safe_text(item.get("translated", ""))}
            if isinstance(item.get("time"), str):
                entry["time"] = item["time"][:40]
            clean.append(entry)
        started = started or self.now()
        ended = ended or started
        expires = started + timedelta(days=retention_days)
        payload = seal(json.dumps({"segments": clean}, ensure_ascii=False).encode("utf-8"), self.passphrase)
        with self.lock:
            cur = self.db.execute("INSERT INTO sessions(created_utc, ended_utc, source, target, segments, expires_utc, blob)"
                                  " VALUES(?,?,?,?,?,?,?)",
                                  (started.isoformat(), ended.isoformat(), source, target, len(clean),
                                   expires.isoformat(), payload))
            self.db.commit()
            return cur.lastrowid

    def list_sessions(self):
        with self.lock:
            rows = self.db.execute("SELECT id, created_utc, ended_utc, source, target, segments, expires_utc"
                                   " FROM sessions ORDER BY id").fetchall()
        return [dict(id=r[0], created=r[1], ended=r[2], source=r[3], target=r[4],
                     segments=r[5], expires=r[6]) for r in rows]

    def get_session(self, session_id):
        self._require_key()
        with self.lock:
            row = self.db.execute("SELECT created_utc, ended_utc, source, target, segments, expires_utc, blob"
                                  " FROM sessions WHERE id=?", (session_id,)).fetchone()
        if row is None:
            raise ValueError("Meeting not found")
        segments = json.loads(unseal(row[6], self.passphrase).decode("utf-8"))["segments"]
        return dict(id=session_id, created=row[0], ended=row[1], source=row[2], target=row[3],
                    expires=row[5], segments=segments)

    def search(self, term, max_matches=MAX_SEARCH_MATCHES):
        """Find a term across unlocked sessions; plaintext exists only in memory.

        Returns bounded per-session match lists with small excerpts. Sessions
        are decrypted one at a time and nothing is written to disk.
        """
        self._require_key()
        if not isinstance(term, str) or not 1 <= len(term.strip()) <= MAX_SEARCH_TERM \
                or any(ord(c) < 32 for c in term):
            raise ValueError("Invalid search term")
        if not isinstance(max_matches, int) or isinstance(max_matches, bool) or not 1 <= max_matches <= MAX_SEARCH_MATCHES:
            raise ValueError("Search match limit must be 1-%d" % MAX_SEARCH_MATCHES)
        needle = term.strip().casefold()
        results = []
        for meta in self.list_sessions():
            session = self.get_session(meta["id"])
            languages = {"original": session["source"], "translated": session["target"]}
            matches = []
            for index, segment in enumerate(session["segments"]):
                for field in ("original", "translated"):
                    text = segment.get(field) or ""
                    folded = text.casefold()
                    pos = folded.find(needle)
                    while pos != -1 and len(matches) < max_matches:
                        start = max(0, pos - SEARCH_CONTEXT)
                        end = min(len(text), pos + len(needle) + SEARCH_EXCERPT - SEARCH_CONTEXT)
                        matches.append({"segment": index, "channel": segment.get("channel"),
                                        "language": languages[field], "time": segment.get("time", ""),
                                        "excerpt": ("…" if start else "") + text[start:end]
                                                   + ("…" if end < len(text) else "")})
                        pos = folded.find(needle, pos + len(needle))
                if len(matches) >= max_matches:
                    break
            if matches:
                results.append({"session": meta["id"], "count": len(matches), "matches": matches})
        return results

    def delete_session(self, session_id):
        with self.lock:
            self.db.execute("DELETE FROM sessions WHERE id=?", (session_id,))
            self.db.commit()


def enroll(path, profile):
    from .voice_vault import trusted_keyring
    if not isinstance(profile, str) or not 1 <= len(profile) <= 128 or not all(c.isalnum() or c in "_-" for c in profile):
        raise ValueError("Invalid history profile identifier")
    ring = trusted_keyring()
    if ring.get_password(SERVICE, profile):
        raise ValueError("History profile already exists")
    passphrase = secrets.token_urlsafe(32)
    HistoryStore(path, passphrase).close()
    try:
        ring.set_password(SERVICE, profile, passphrase)
    except Exception:
        Path(path).unlink(missing_ok=True)
        raise
    print("Encrypted meeting history enrolled; recordings stay opt-in.")


MAX_BATCH_FILES = 50
MAX_IMPORT_BYTES = 64 * 1024 * 1024


def transcribe_file(store, providers_box, source, args):
    """Decode, transcribe and seal one recording; returns a JSON-ready result.

    Per-file problems never raise: they come back as ``error`` entries with
    guidance-style messages only. ``providers_box`` is a one-element list so
    callers can keep providers loaded across a batch or a watch loop.
    """
    from .providers import load_providers, decode_audio, ProviderError
    result = {"file": str(source)}
    try:
        if not source.is_file() or source.stat().st_size > MAX_IMPORT_BYTES:
            raise ValueError("Invalid meeting audio file")
        if providers_box[0] is None:
            needs = ("asr", "translator") if args.target and args.target != args.source else ("asr",)
            providers_box[0] = load_providers(args.config, False, needs)
            if providers_box[0].asr is None:
                raise ValueError("Importing a meeting needs a profile with a local transcriber")
        pcm = decode_audio(source.read_bytes())
        text = providers_box[0].asr.transcribe(pcm, args.source).strip()
        if providers_box[0].fillers is not None:
            text = providers_box[0].fillers.strip(text, args.source) or text
        if not text:
            raise ValueError("No speech detected in the meeting file")
        translated = text
        if args.target and args.target != args.source:
            if providers_box[0].s2s is not None:
                server = providers_box[0].s2s
                if server.format == "openai-realtime":
                    # Built around one phrase: a recording could come back incomplete.
                    raise ValueError("The openai-realtime speech server cannot translate recordings; "
                                     "use a profile with a local translator")
                _, translated = server.translate_text(pcm, args.target, args.source)
            else:
                translated = providers_box[0].translator.translate(text, args.source, args.target)
        result["session"] = store.add_session(args.source, args.target or args.source,
                                              [{"channel": 0, "original": text, "translated": translated}],
                                              retention_days=args.retention_days)
        result["source"] = args.source
        result["target"] = args.target or args.source
        result["retention_days"] = args.retention_days
    except (ProviderError, ValueError, OSError) as exc:
        # Guidance-style messages only, never raw provider bodies or audio.
        result["error"] = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
    return result


def import_meeting(args):
    """Transcribe one or more recordings into the encrypted history.

    Each file is independent: a failure is recorded as an error result and
    the batch continues. Providers load once for the whole batch.
    """
    inputs = [Path(name).expanduser().resolve() for name in args.input]
    if not 1 <= len(inputs) <= MAX_BATCH_FILES:
        raise ValueError("Batch import accepts 1-%d files" % MAX_BATCH_FILES)
    providers_box = [None]
    failures = 0
    store = HistoryStore(Path(args.db) if args.db else default_db(),
                         unlock_passphrase(args.keyring_profile, args.passphrase_file))
    try:
        for index, source in enumerate(inputs, 1):
            print("Importing %s (%d/%d)..." % (source.name, index, len(inputs)), file=sys.stderr)
            result = transcribe_file(store, providers_box, source, args)
            failures += "error" in result
            print(json.dumps(result, ensure_ascii=False))
    finally:
        store.close()
    return 1 if failures else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    def db_arg(p):
        p.add_argument("--db", help="History database path (default: data root)")
        return p
    def key_args(p):
        p.add_argument("--keyring-profile", help="Native OS vault profile holding the history key")
        p.add_argument("--passphrase-file", help="File with the history passphrase")
        return p
    enroll_p = db_arg(sub.add_parser("enroll"))
    enroll_p.add_argument("--keyring-profile", required=True)
    db_arg(sub.add_parser("list"))
    show_p = key_args(db_arg(sub.add_parser("show")))
    show_p.add_argument("--session", type=int, required=True)
    export_p = key_args(db_arg(sub.add_parser("export")))
    export_p.add_argument("--session", type=int, required=True)
    export_p.add_argument("--format", choices=FORMATS, required=True)
    export_p.add_argument("--output", required=True)
    export_p.add_argument("--mono", action="store_true", help="export the original text only")
    search_p = key_args(db_arg(sub.add_parser("search")))
    search_p.add_argument("--term", required=True)
    delete_p = db_arg(sub.add_parser("delete"))
    delete_p.add_argument("--session", type=int, required=True)
    delete_p.add_argument("--confirm-delete", action="store_true")
    db_arg(sub.add_parser("prune"))
    import_p = key_args(db_arg(sub.add_parser("import")))
    import_p.add_argument("--config", required=True)
    import_p.add_argument("--input", required=True, nargs="+",
                          help="One or more audio recordings (batch of up to %d files)" % MAX_BATCH_FILES)
    import_p.add_argument("--source", choices=("en", "es"), required=True)
    import_p.add_argument("--target", choices=("en", "es"))
    import_p.add_argument("--retention-days", type=int, default=RETENTION_DAYS)
    from .watch_folders import add_subcommand
    add_subcommand(sub, key_args, db_arg)
    args = parser.parse_args(argv)
    path = Path(args.db) if args.db else default_db()
    try:
        if args.action == "enroll":
            enroll(path, args.keyring_profile)
            return 0
        if args.action == "import":
            return import_meeting(args)
        if args.action == "watch":
            from .watch_folders import watch_directories
            return watch_directories(args)
        if not path.is_file():
            raise ValueError("No meeting history yet; enroll first: python -m voxbridge.history enroll --keyring-profile NAME")
        if args.action == "delete":
            if not args.confirm_delete:
                raise ValueError("Explicit delete confirmation required")
            HistoryStore(path).delete_session(args.session)
            print("Meeting deleted; any original recordings or backups remain user-managed.")
            return 0
        if args.action == "prune":
            print("Pruned", HistoryStore(path).prune(), "expired meetings.")
            return 0
        if args.action == "list":
            print(json.dumps(HistoryStore(path).list_sessions(), ensure_ascii=False))
            return 0
        store = HistoryStore(path, unlock_passphrase(args.keyring_profile, args.passphrase_file))
        try:
            if args.action == "search":
                # Excerpts are transcript content and stay on this terminal only.
                print(json.dumps({"term": args.term.strip(), "meetings": store.search(args.term)},
                                 ensure_ascii=False))
                return 0
            if args.action == "export":
                session = store.get_session(args.session)
                text = format_session(session, args.format, mono=args.mono)
                out = Path(args.output).expanduser().resolve()
                if out.exists():
                    raise ValueError("Output file already exists; choose a different path")
                with open(out, "xb") as export:
                    export.write(text.encode("utf-8"))
                # Only a bounded summary reaches the terminal, never transcript contents.
                print(json.dumps({"output": str(out), "format": args.format,
                                  "session": args.session, "segments": len(session["segments"])}))
                return 0
            print(json.dumps(store.get_session(args.session), ensure_ascii=False))
        finally:
            store.close()
        return 0
    except (ValueError, OSError, KeyError, RuntimeError) as exc:
        # CLI failures show configuration guidance, never transcript contents.
        print("Meeting history:", str(exc) if isinstance(exc, ValueError) else type(exc).__name__, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())