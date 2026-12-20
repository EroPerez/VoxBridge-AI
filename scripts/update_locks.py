#!/usr/bin/env python3
"""Generate fully pinned, hash-verified lockfiles for every requirements-*.txt.

The requirements-*.txt files declare version ranges for humans; the locks/*.txt
files are the machine-checked resolution of those ranges and are what CI and
`install_desktop.py` install (`pip install --require-hashes -r locks/<name>.txt`).

For each requirements file this script resolves with uv for every target the
release matrix supports (CPython 3.11 on Linux/macOS/Windows, x64 and arm64)
and merges the six resolutions into one lockfile:

* a package resolved to the same version on every target becomes a single
  pinned entry; uv lists the SHA-256 of every PyPI file for that version, so
  the entry is portable across all platforms and architectures;
* a package whose version differs per target (e.g. no arm64 macOS wheel for
  the newest release) becomes one entry per version, each with an environment
  marker selecting exactly the targets that resolved to it.

Modes:
  (default)          regenerate locks/ and validate them;
  --check            regenerate into a temp dir and fail on any drift from
                     the committed locks (CI freshness gate);
  --audit-list       print one `name==version` line per distinct locked
                     package (markers stripped) for pip-audit;
  --audit-bulk       like --audit-list but only packages locked at a single
                     version everywhere (one pip-audit batch);
  --audit-multi      one `name==version` line per pin for packages locked at
                     different versions in different locks (audit each alone);
  NAME [NAME ...]    only process the given lock names (e.g. `local`).

Requires `uv` on PATH (or $UV_BIN). Network access to PyPI is required.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK_DIR = ROOT / "locks"
PYTHON_FLOOR = "3.11"  # oldest supported runtime; newer ones are validated below
VERIFY_VERSION = "3.12"  # the newer supported minor the locks must stay valid for

# Release-matrix targets: (uv --python-platform value, pip marker atom, env overrides).
# platform_machine values follow what pip reports on each OS/architecture.
#
# uv assumes a macOS 13 deployment target, but torch >=2.12 only ships
# macosx_14_0_arm64 wheels. Without the override the resolver silently falls
# back to torch 2.11 (and the setuptools <82 it pins), both of which have known
# advisories. Declaring the 14.0 floor makes the resolver pick current wheels
# and makes older macOS fail loudly instead of installing vulnerable versions.
MACOS_DEPLOYMENT_TARGET = {"MACOSX_DEPLOYMENT_TARGET": "14.0"}
TARGETS = [
    ("x86_64-unknown-linux-gnu", 'sys_platform == "linux" and platform_machine == "x86_64"', {}),
    ("aarch64-unknown-linux-gnu", 'sys_platform == "linux" and platform_machine == "aarch64"', {}),
    ("x86_64-apple-darwin", 'sys_platform == "darwin" and platform_machine == "x86_64"',
     MACOS_DEPLOYMENT_TARGET),
    ("aarch64-apple-darwin", 'sys_platform == "darwin" and platform_machine == "arm64"',
     MACOS_DEPLOYMENT_TARGET),
    ("x86_64-pc-windows-msvc", 'sys_platform == "win32" and platform_machine == "AMD64"', {}),
    ("aarch64-pc-windows-msvc", 'sys_platform == "win32" and platform_machine == "ARM64"', {}),
]

ENTRY_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)==([^\s;\\]+)")
HASH_RE = re.compile(r"^\s+--hash=sha256:([0-9a-f]{64})")


def find_uv():
    uv = os.environ.get("UV_BIN") or shutil.which("uv")
    if not uv:
        raise SystemExit("uv not found; install it (pip install uv) or set UV_BIN")
    return uv


def uv_version(uv):
    try:
        out = subprocess.run([uv, "--version"], capture_output=True, text=True, check=True)
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "uv (unknown version)"


class TargetUnsatisfiable(Exception):
    """uv found no resolution for one target (e.g. no wheel for that platform)."""


def compile_target(uv, req, platform, out_path, env_overrides=None, constraint=None):
    cmd = [uv, "pip", "compile", str(req), "--generate-hashes", "--no-header",
           "--python-version", PYTHON_FLOOR, "--python-platform", platform,
           "-o", str(out_path)]
    if constraint:
        cmd += ["-c", str(constraint)]
    env = dict(os.environ, **(env_overrides or {}))
    result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if result.returncode:
        output = (result.stderr or result.stdout).strip()
        if "No solution found" in output:
            hint = [line for line in output.splitlines() if line.startswith("hint:")
                    or "wheels are available" in line.lower()]
            raise TargetUnsatisfiable("\n".join(hint) or output.splitlines()[-1])
        tail = "\n".join(output.splitlines()[-15:])
        raise SystemExit(f"uv pip compile failed for {req} on {platform}:\n{tail}")


def shared_solution(uv, platform, env_overrides, directory):
    """Resolve everything that can share a venv at once; return (file, stems covered).

    Installers combine several locks in one `pip install`, so their pins must
    agree. The torch stacks are left out on targets where they cannot resolve.
    """
    stems = [path.stem.removeprefix("requirements-") for path in requirements_files([])]
    for excluded in ((), ("clone",), ("clone", "phoneme")):
        covered = [stem for stem in stems if stem not in excluded]
        union = directory / f"union-{platform}.in"
        union.write_text("".join(f"-r {(ROOT / f'requirements-{stem}.txt').as_posix()}\n"
                                 for stem in covered), encoding="utf-8")
        solution = directory / f"union-{platform}.txt"
        try:
            compile_target(uv, union, platform, solution, env_overrides)
            return solution, set(covered)
        except TargetUnsatisfiable:
            continue
    raise SystemExit(f"the requirements files cannot be installed together on {platform}")


def parse_lock(text):
    """Parse a uv-compiled requirements file into {name: (version, hashes, via)}."""
    resolved = {}
    name = version = None
    hashes, via = [], []
    in_via_block = False
    for line in text.splitlines():
        hash_match = HASH_RE.match(line)
        if hash_match and name:
            hashes.append(hash_match.group(1))
            continue
        stripped = line.strip()
        if stripped.startswith("#"):
            if name is None:
                continue
            comment = stripped.lstrip("#").strip()
            if comment == "via":
                in_via_block = True  # the sources follow on indented comment lines
            elif comment.startswith("via "):
                via.extend(part.strip() for part in comment[4:].split(",") if part.strip())
                in_via_block = False
            elif in_via_block and comment:
                via.extend(part.strip() for part in comment.split(",") if part.strip())
            continue
        match = ENTRY_RE.match(line)
        if match:
            if name:
                resolved[name] = (version, hashes, via)
            name, version, hashes, via = match.group(1), match.group(2), [], []
            in_via_block = False
    if name:
        resolved[name] = (version, hashes, via)
    # Constraint files live in a temporary directory; naming them would make every run differ.
    return {name: (version, hashes, [item for item in via if not item.startswith("-c ")])
            for name, (version, hashes, via) in resolved.items()}


def merge_targets(per_target):
    """Merge per-target resolutions (target-indexed) into {name: {version: {...}}}."""
    merged = {}
    for target_index, resolution in per_target:
        for name, (version, hashes, via) in resolution.items():
            slot = merged.setdefault(name, {}).setdefault(
                version, {"hashes": set(), "via": [], "targets": []})
            slot["hashes"].update(hashes)
            for item in via:
                if item not in slot["via"]:
                    slot["via"].append(item)
            slot["targets"].append(target_index)
    return merged


def marker_for(targets, total):
    if len(targets) == total:
        return ""  # installs on every satisfiable target; no marker needed
    atoms = [TARGETS[index][1] for index in targets]
    if len(atoms) == 1:
        return " ; " + atoms[0]
    return " ; " + " or ".join(f"({atom})" for atom in atoms)


def render(stem, merged, tool, unsatisfiable, total):
    lines = [
        f"# locks/{stem}.txt — pinned, hash-verified resolution of requirements-{stem}.txt",
        "# Generated by scripts/update_locks.py; do not edit by hand.",
        f"# Resolved with {tool} for CPython {PYTHON_FLOOR} on every release-matrix",
        "# target (Linux/macOS/Windows, x64 and arm64). Unmarked entries install on",
        "# every target; marked entries pin the version the resolver picked for those",
        "# targets only (e.g. when a newer release has no wheel for one of them).",
        "# macOS targets assume a 14.0 deployment target (the floor for current",
        "# torch wheels); older macOS fails loudly instead of getting old pins.",
        f"# Install with: python -m pip install --require-hashes -r locks/{stem}.txt",
        f"# Regenerate after editing requirements-{stem}.txt: python scripts/update_locks.py {stem}",
    ]
    for platform, hint in unsatisfiable:
        lines.append(f"# NOTE: {platform} could not be resolved for these ranges (upstream")
        lines.append("# publishes no distribution for it); installation there fails loudly,")
        lines.append("# exactly like the range file always did. uv said:")
        lines.extend(f"#   {line}" for line in hint.splitlines())
    for name in sorted(merged, key=str.lower):
        versions = merged[name]
        for version in sorted(versions, reverse=True):
            slot = versions[version]
            lines.append(f"{name}=={version}{marker_for(slot['targets'], total)} \\")
            digests = sorted(slot["hashes"])
            for position, digest in enumerate(digests):
                suffix = " \\" if position < len(digests) - 1 else ""
                lines.append(f"    --hash=sha256:{digest}{suffix}")
            via = sorted(set(slot["via"]))
            if len(via) == 1:
                lines.append(f"    # via {via[0]}")
            elif via:
                lines.append("    # via")
                lines.extend(f"    #   {item}" for item in via)
            lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def version_tuple(text):
    parts = []
    for chunk in text.split("."):
        match = re.match(r"\d+", chunk)
        if not match:
            return None
        parts.append(int(match.group(0)))
    return tuple(parts)


VERIFY_TUPLE = version_tuple(VERIFY_VERSION)


def specifier_supports(clause):
    """True/False if the supported minor satisfies one requires_python clause, None if unknown."""
    match = re.match(r"^(>=|<=|==|!=|>|<)\s*([0-9][0-9.]*(?:\.\*)?)$", clause.strip())
    if not match:
        return None
    operator, bound = match.groups()
    if bound.endswith(".*"):
        if operator != "!=":
            return None  # wildcards outside != are rare; do not guess
        prefix = bound[:-2] + "."
        return not ".".join(map(str, VERIFY_TUPLE)).startswith(prefix)
    right = version_tuple(bound)
    if right is None:
        return None
    width = max(len(VERIFY_TUPLE), len(right))
    left = VERIFY_TUPLE + (0,) * (width - len(VERIFY_TUPLE))
    right = right + (0,) * (width - len(right))
    return {
        ">=": left >= right, "<=": left <= right,
        ">": left > right, "<": left < right,
        "==": left == right, "!=": left != right,
    }[operator]


def validate(contents, warn):
    """Every locked version must still declare support for the newer Python minor."""
    cache = {}
    incompatible = []
    warned = set()
    for content in contents:
        for line in content.splitlines():
            match = ENTRY_RE.match(line)
            if not match:
                continue
            name, version = match.group(1), match.group(2)
            key = (name.lower(), version)
            if key not in cache:
                try:
                    with urllib.request.urlopen(
                            f"https://pypi.org/pypi/{name}/{version}/json", timeout=30) as response:
                        metadata = json.load(response)
                    cache[key] = metadata["info"].get("requires_python") or ""
                except Exception as exc:  # a network hiccup must not fail a valid lock
                    warn(f"could not verify {name}=={version} against PyPI: {exc}")
                    cache[key] = None
            requires_python = cache[key]
            if not requires_python:
                continue
            for clause in requires_python.split(","):
                verdict = specifier_supports(clause)
                if verdict is False:
                    incompatible.append(f"{name}=={version} requires Python {requires_python!r}")
                    break
                if verdict is None:
                    note = (name, version, clause)
                    if note not in warned:
                        warned.add(note)
                        warn(f"unrecognized requires_python clause {clause.strip()!r} "
                             f"in {requires_python!r} for {name}=={version}")
    return incompatible


def requirements_files(names):
    candidates = sorted(ROOT.glob("requirements-*.txt"))
    if names:
        wanted = set(names)
        candidates = [path for path in candidates if path.stem.removeprefix("requirements-") in wanted]
        missing = wanted - {path.stem.removeprefix("requirements-") for path in candidates}
        if missing:
            raise SystemExit(f"unknown lock name(s): {', '.join(sorted(missing))}")
    return candidates


def generate(req_files, destination, warn, announce=True):
    """Resolve every requirements file for every target; return {stem: content}."""
    uv = find_uv()
    tool = uv_version(uv)
    generated = {}
    workspace = tempfile.TemporaryDirectory()
    shared = [shared_solution(uv, platform, env_overrides, Path(workspace.name))
              for platform, _atom, env_overrides in TARGETS]
    for req in req_files:
        stem = req.stem.removeprefix("requirements-")
        per_target = []
        unsatisfiable = []
        for target_index, (platform, _atom, env_overrides) in enumerate(TARGETS):
            with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as handle:
                out_path = Path(handle.name)
            try:
                try:
                    solution, covered = shared[target_index]
                    compile_target(uv, req, platform, out_path, env_overrides,
                                   solution if stem in covered else None)
                    per_target.append((target_index,
                                       parse_lock(out_path.read_text(encoding="utf-8"))))
                except TargetUnsatisfiable as exc:
                    # Upstream publishes no distribution for this target (e.g. torch
                    # >=2.9 has no Intel macOS wheels). Keep the lock installable on
                    # the rest; installation on this target must still fail loudly.
                    unsatisfiable.append((platform, str(exc)))
                    warn(f"requirements-{stem}.txt is unsatisfiable on {platform}; "
                         "entries stay unmarked so installs there fail loudly")
            finally:
                out_path.unlink(missing_ok=True)
        if not per_target:
            raise SystemExit(f"requirements-{stem}.txt is unsatisfiable on every target")
        content = render(stem, merge_targets(per_target), tool, unsatisfiable, len(per_target))
        destination.mkdir(parents=True, exist_ok=True)
        path = destination / f"{stem}.txt"
        path.write_text(content, encoding="utf-8", newline="\n")
        generated[stem] = content
        if announce:
            try:
                shown = path.relative_to(ROOT)
            except ValueError:
                shown = path
            print("wrote", shown)
    workspace.cleanup()
    return generated


def audit_pins():
    """Distinct (name, version) pairs across every lock, markers stripped."""
    pairs = set()
    for path in sorted(LOCK_DIR.glob("*.txt")):
        for line in path.read_text(encoding="utf-8").splitlines():
            match = ENTRY_RE.match(line)
            if match:
                pairs.add((match.group(1), match.group(2)))
    return pairs


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("names", nargs="*", help="only process these lock names (e.g. local cloud)")
    parser.add_argument("--check", action="store_true",
                        help="fail if regenerating would change the committed locks")
    parser.add_argument("--audit-list", action="store_true",
                        help="print one name==version line per distinct locked package")
    parser.add_argument("--audit-bulk", action="store_true",
                        help="print locked packages that have a single version everywhere "
                             "(one pip-audit batch)")
    parser.add_argument("--audit-multi", action="store_true",
                        help="print one name==version line per pin for packages locked at "
                             "different versions in different locks (audit each separately)")
    parser.add_argument("--no-validate", action="store_true",
                        help="skip the PyPI requires_python verification for the newer Python minor")
    args = parser.parse_args()

    def warn(message):
        print(f"warning: {message}", file=sys.stderr)

    if args.audit_list or args.audit_bulk or args.audit_multi:
        by_name = {}
        for name, version in audit_pins():
            by_name.setdefault(name.lower(), []).append((name, version))
        lines = []
        for entries in by_name.values():
            versions = {version for _, version in entries}
            display = entries[0][0]
            if len(versions) == 1:
                if args.audit_list or args.audit_bulk:
                    lines.append(f"{display}=={entries[0][1]}")
            elif args.audit_list or args.audit_multi:
                for version in sorted(versions):
                    lines.append(f"{display}=={version}")
        print("\n".join(sorted(lines, key=str.lower)))
        return

    req_files = requirements_files(args.names)
    if not req_files:
        raise SystemExit("no requirements-*.txt files found")

    if args.check:
        with tempfile.TemporaryDirectory() as temp:
            generated = generate(req_files, Path(temp), warn, announce=False)
            drift = [stem for stem, content in generated.items()
                     if not (LOCK_DIR / f"{stem}.txt").exists()
                     or (LOCK_DIR / f"{stem}.txt").read_text(encoding="utf-8") != content]
        incompatible = [] if args.no_validate else validate(generated.values(), warn)
        if drift:
            for stem in drift:
                print(f"DRIFT: locks/{stem}.txt does not match its requirements file", file=sys.stderr)
            print("Regenerate with: python scripts/update_locks.py", file=sys.stderr)
            raise SystemExit(1)
        if incompatible:
            for item in incompatible:
                print(f"INCOMPATIBLE with Python {VERIFY_VERSION}: {item}", file=sys.stderr)
            raise SystemExit(1)
        print(f"All {len(generated)} locks match their requirements files.")
        return

    incompatible = [] if args.no_validate else validate(generate(req_files, LOCK_DIR, warn).values(), warn)
    if incompatible:
        for item in incompatible:
            print(f"INCOMPATIBLE with Python {VERIFY_VERSION}: {item}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()