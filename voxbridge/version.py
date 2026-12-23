"""The version shown in Studio.

Frozen builds carry a ``VERSION`` file written by ``scripts/build_executable.py``;
a source checkout asks git. Neither present means the version is unknown.
"""
from functools import lru_cache
import os
from pathlib import Path
import subprocess

PACKAGE = Path(__file__).resolve().parent


def describe(root):
    """``git describe`` of a checkout without the leading ``v``, or an empty string."""
    if not (root / ".git").exists():
        return ""
    try:
        out = subprocess.run(["git", "describe", "--tags", "--always"], cwd=root, check=True,
                             capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.removeprefix("v")


def build_version(root):
    """Version to stamp into a build: the release job's, else the checkout's."""
    return os.environ.get("VERSION", "").strip() or describe(root)


@lru_cache(maxsize=1)
def app_version():
    try:
        return (PACKAGE / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return describe(PACKAGE.parent)
