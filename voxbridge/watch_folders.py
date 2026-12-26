"""Foreground, opt-in watcher that imports new recordings into the encrypted history.

Privacy posture: ``watch`` is a single explicit command the user runs against
named directories. It never installs daemons, never touches the network and
never imports files that already existed at startup — the first scan is only
a baseline, so existing recordings stay a deliberate ``import --input``
action. Directory lists are allowlists per invocation, file counts and sizes
are bounded, symlinks escaping an allowlisted directory are ignored, hidden
and non-audio files are skipped, and every history write goes through the
usual profile/keyring consent gates. Transcripts never reach the terminal:
stdout carries bounded JSON summaries only.
"""
import json
import stat
import sys
import time
from pathlib import Path

from .history import RETENTION_DAYS, HistoryStore, default_db, transcribe_file, unlock_passphrase

WATCH_EXTENSIONS = (".wav", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".flac",
                    ".wma", ".aiff", ".mp4", ".m4v", ".mov", ".mkv", ".webm")
MAX_WATCH_DIRS = 8
MAX_WATCH_PER_CYCLE = 50
DEFAULT_WATCH_PER_CYCLE = 10
DEFAULT_WATCH_INTERVAL = 5
MAX_WATCH_INTERVAL = 3600
MAX_WATCH_SIZE_MIB = 64


def add_subcommand(sub, key_args, db_arg):
    """Register the ``watch`` subcommand sharing the import consent arguments."""
    watch_p = key_args(db_arg(sub.add_parser(
        "watch", help="opt-in foreground import of new recordings in a directory")))
    watch_p.add_argument("--dir", required=True, nargs="+",
                         help="allowlisted directories to watch (1-%d)" % MAX_WATCH_DIRS)
    watch_p.add_argument("--config", required=True)
    watch_p.add_argument("--source", choices=("en", "es"), required=True)
    watch_p.add_argument("--target", choices=("en", "es"))
    watch_p.add_argument("--retention-days", type=int, default=RETENTION_DAYS)
    watch_p.add_argument("--interval", type=int, default=DEFAULT_WATCH_INTERVAL,
                         help="seconds between scans (1-%d)" % MAX_WATCH_INTERVAL)
    watch_p.add_argument("--once", action="store_true",
                         help="import currently eligible files and exit")
    watch_p.add_argument("--max-files", type=int, default=DEFAULT_WATCH_PER_CYCLE,
                         help="import cap per scan cycle (1-%d)" % MAX_WATCH_PER_CYCLE)
    watch_p.add_argument("--max-size", type=int, default=MAX_WATCH_SIZE_MIB,
                         help="per-file size cap in MiB (1-%d)" % MAX_WATCH_SIZE_MIB)


def scan_directory(directory, max_bytes):
    """Eligible regular files inside one allowlisted directory, symlink-safe."""
    root = directory.resolve()
    found = []
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return found
    for path in entries:
        if path.name.startswith(".") or path.suffix.lower() not in WATCH_EXTENSIONS:
            continue
        try:
            resolved = path.resolve()
            if not resolved.is_relative_to(root):
                continue
            info = resolved.stat()
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= max_bytes:
            continue
        found.append((resolved, info))
    return found


def watch_directories(args):
    """Run the watch loop; returns 1 when any file failed, 0 otherwise."""
    directories = []
    for name in args.dir:
        directory = Path(name).expanduser()
        if not directory.is_dir():
            raise ValueError("Watch directory does not exist: %s" % directory)
        directories.append(directory.resolve())
    if not 1 <= len(directories) <= MAX_WATCH_DIRS:
        raise ValueError("Watch accepts 1-%d directories" % MAX_WATCH_DIRS)
    if not 1 <= args.max_files <= MAX_WATCH_PER_CYCLE:
        raise ValueError("Watch per-cycle file cap must be 1-%d" % MAX_WATCH_PER_CYCLE)
    if not 1 <= args.max_size <= MAX_WATCH_SIZE_MIB:
        raise ValueError("Watch per-file size cap must be 1-%d MiB" % MAX_WATCH_SIZE_MIB)
    if not args.once and not 1 <= args.interval <= MAX_WATCH_INTERVAL:
        raise ValueError("Watch scan interval must be 1-%d seconds" % MAX_WATCH_INTERVAL)
    max_bytes = args.max_size * 1024 * 1024
    store = HistoryStore(Path(args.db) if args.db else default_db(),
                         unlock_passphrase(args.keyring_profile, args.passphrase_file))
    providers_box = [None]
    processed = set()
    failures = 0
    try:
        if args.once:
            pending = [path for directory in directories
                       for path, _ in scan_directory(directory, max_bytes)]
            if len(pending) > args.max_files:
                print("Warning: %d eligible files exceed the --max-files cap of %d; "
                      "the rest stay untouched." % (len(pending), args.max_files),
                      file=sys.stderr)
            for path in pending[:args.max_files]:
                print("Importing %s..." % path.name, file=sys.stderr)
                result = transcribe_file(store, providers_box, path, args)
                processed.add(path)
                failures += "error" in result
                print(json.dumps(result, ensure_ascii=False))
        else:
            print("Watching %d allowlisted %s for new recordings. Files already present "
                  "are only baselined; use import --input for existing recordings. "
                  "Ctrl-C stops." % (len(directories), "directory" if len(directories) == 1 else "directories"),
                  file=sys.stderr)
            last_seen = {}
            try:
                while True:
                    stable = []
                    for directory in directories:
                        for path, info in scan_directory(directory, max_bytes):
                            stamp = (info.st_size, info.st_mtime)
                            if path in processed:
                                continue
                            if last_seen.get(path) == stamp:
                                stable.append(path)
                            else:
                                last_seen[path] = stamp
                    for path in stable[:args.max_files]:
                        print("Importing %s..." % path.name, file=sys.stderr)
                        result = transcribe_file(store, providers_box, path, args)
                        processed.add(path)
                        failures += "error" in result
                        print(json.dumps(result, ensure_ascii=False))
                    time.sleep(args.interval)
            except KeyboardInterrupt:
                print("Watch stopped.", file=sys.stderr)
    finally:
        store.close()
    return 1 if failures else 0