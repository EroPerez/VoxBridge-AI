"""JACK audio backend — phase 1: the discovery contract (docs/audio-backends.md §1).

Opt-in Linux backend: ``VOXBRIDGE_LINUX_BACKEND=jack`` routes Studio discovery
and session spawning here instead of the PipeWire-Pulse bridge. The session
protocol (phase 2, backlog F1-06) is not implemented yet: ``start`` fails
closed with an actionable message so nobody runs a half-backed session.

Direction mapping (JACK over PipeWire or jackd): a node that *emits* audio
exposes output (playback) ports — microphones and application playback both
live there — so output ports become VoxBridge **sources**; nodes that *consume*
audio expose input (capture) ports — speakers — so input ports become **sinks**.

Fail-closed rules (contract §1/§3):
- No libjack, no server, or a server without port introspection exits non-zero
  with a human message on stderr and prints no partial JSON.
- ``voxbridge_*`` clients are our own virtual endpoints: never listed.
"""
from __future__ import annotations

import ctypes
import json
import os
import sys

JACK_PORT_IS_INPUT = 1 << 0
JACK_PORT_IS_OUTPUT = 1 << 1
VIRTUAL_PREFIX = "voxbridge_"

_FALLBACK_LIBS = (
    "libjack.so.0",
    "/usr/lib64/pipewire-0.3/jack/libjack.so.0",
    "libjack.so",
)


class JackError(RuntimeError):
    """Discovery or session cannot proceed; the message is user-facing."""


def load_library():
    """Load libjack; honours VOXBRIDGE_JACK_LIB, then ldconfig, then known paths."""
    candidates = [os.environ.get("VOXBRIDGE_JACK_LIB"), *_FALLBACK_LIBS]
    last = None
    for candidate in candidates:
        if not candidate:
            continue
        try:
            return ctypes.CDLL(candidate)
        except OSError as exc:
            last = exc
    raise JackError(
        "No se encontró libjack. Instala el soporte JACK (pipewire-jack o jackd) "
        "o fija VOXBRIDGE_JACK_LIB."
    ) from last


class JackServer:
    """Thin ctypes surface over the libjack calls discovery needs.

    jack2 (and the PipeWire libjack clone) expose ``jack_get_ports`` as a
    NULL-terminated array of port *name* strings; port handles are small ids
    resolved with ``jack_port_by_name``. Passing name pointers where handles
    are expected fails validation, so the two are kept strictly apart here.
    """

    def __init__(self, lib):
        self.lib = lib
        lib.jack_client_open.restype = ctypes.c_void_p
        lib.jack_client_open.argtypes = [ctypes.c_char_p, ctypes.c_uint,
                                         ctypes.POINTER(ctypes.c_int)]
        lib.jack_get_ports.restype = ctypes.c_void_p
        lib.jack_get_ports.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                       ctypes.c_char_p, ctypes.c_uint]
        lib.jack_port_by_name.restype = ctypes.c_void_p
        lib.jack_port_by_name.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lib.jack_port_name.restype = ctypes.c_char_p
        lib.jack_port_name.argtypes = [ctypes.c_void_p]
        lib.jack_port_flags.restype = ctypes.c_uint
        lib.jack_port_flags.argtypes = [ctypes.c_void_p]
        lib.jack_client_close.argtypes = [ctypes.c_void_p]

    def open(self, name: str):
        status = ctypes.c_int(0)
        client = self.lib.jack_client_open(name.encode(), 0, ctypes.byref(status))
        if not client:
            raise JackError(
                "No hay servidor JACK accesible (estado %s). Inicia PipeWire con "
                "soporte JACK o jackd, y reintenta." % status.value
            )
        return client

    def port_names(self, client) -> list:
        table = self.lib.jack_get_ports(client, None, None, 0)
        out = []
        if not table:
            return out
        holder = ctypes.cast(table, ctypes.POINTER(ctypes.c_char_p))
        index = 0
        while holder[index] and index < 4096:
            out.append(holder[index].decode(errors="replace"))
            index += 1
        return out

    def resolve(self, client, name: str):
        return self.lib.jack_port_by_name(client, name.encode())

    def name(self, handle):
        raw = self.lib.jack_port_name(handle)
        return raw.decode(errors="replace") if raw else None

    def flags(self, handle):
        return self.lib.jack_port_flags(handle)

    def close(self, client):
        self.lib.jack_client_close(client)


def _entry(full_name: str) -> dict:
    return {"id": full_name, "name": full_name, "default": False,
            "state": "IDLE", "muted": False, "kind": "audio"}


def discover(server: JackServer | None = None) -> dict:
    """Discovery per docs/audio-backends.md §1; raises JackError fail-closed."""
    server = server or JackServer(load_library())
    client = server.open(VIRTUAL_PREFIX + "jack_discovery")
    try:
        sources, sinks, seen = [], [], set()
        for name in server.port_names(client):
            client_name = name.rsplit(":", 1)[0]
            if client_name.startswith(VIRTUAL_PREFIX):
                continue  # our own virtual endpoints stay out of the listing
            handle = server.resolve(client, name)
            if not handle:
                raise JackError(
                    "El servidor JACK listó el puerto %r pero no lo resolvió; "
                    "introspección no fiable. Reintenta con otro servidor JACK."
                    % name
                )
            full = server.name(handle) or name
            if full in seen:
                continue
            seen.add(full)
            flags = server.flags(handle)
            if flags & JACK_PORT_IS_OUTPUT:
                sources.append(_entry(full))
            elif flags & JACK_PORT_IS_INPUT:
                sinks.append(_entry(full))
        return {"sources": sources, "sinks": sinks}
    finally:
        server.close(client)


def jack_available() -> bool:
    """True when a JACK server with working port introspection is reachable."""
    try:
        discover()
        return True
    except (JackError, OSError):
        return False


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print("uso: bridge.py devices --json-devices | start …", file=sys.stderr)
        return 2
    action = argv[0]
    if action == "devices":
        try:
            print(json.dumps(discover()))
            return 0
        except (JackError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
    if action == "start":
        print(
            "La sesión JACK (fase 2, F1-06) aún no está implementada: usa el "
            "backend pipewire-pulse (deja VOXBRIDGE_LINUX_BACKEND sin fijar).",
            file=sys.stderr,
        )
        return 1
    print("acción desconocida: " + action, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())