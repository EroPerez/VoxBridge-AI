"""Shared CPython policy for the local native model stack."""
import sys

SUPPORTED = ((3, 11), (3, 12))
MESSAGE = ("VoxBridge local models require CPython 3.11 or 3.12 (3.12 preferred). "
           "Install it alongside your system Python and recreate the project .venv; "
           "Python 3.13+ is not yet a supported model runtime.")


def supported(version=None, implementation=None):
    if version is None:
        version = sys.version_info
    if implementation is None:
        implementation = sys.implementation.name
    return implementation == "cpython" and tuple(version[:2]) in SUPPORTED


def require_model_python():
    if not supported():
        raise RuntimeError(f"{MESSAGE} Detected {sys.implementation.name} "
                           f"{sys.version_info.major}.{sys.version_info.minor}.")
