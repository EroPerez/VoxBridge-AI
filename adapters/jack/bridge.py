"""JACK audio backend — opt-in Linux backend (docs/audio-backends.md).

``VOXBRIDGE_LINUX_BACKEND=jack`` routes Studio discovery and session spawning
here instead of the PipeWire-Pulse bridge. The session protocol (phase 2,
backlog F1-06) moves audio through the portable PCM core; phase 2b adds echo
cancellation by wiring the shared ``voxbridge.echo`` AcousticFilter (SpeexDSP)
to ``--echo-delay-ms`` exactly like the other platform bridges. A missing
SpeexDSP library or an out-of-range delay fails closed before any port opens.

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

import argparse
import ctypes
import json
import os
import signal
import struct
import subprocess
import sys
import threading
import uuid
from collections import deque
from pathlib import Path

JACK_AUDIO_TYPE = "32 bit float mono audio"   # jack2 only ships float audio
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
        lib.jack_set_process_callback.restype = ctypes.c_int
        lib.jack_set_process_callback.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                                  ctypes.c_void_p]
        lib.jack_port_register.restype = ctypes.c_void_p
        lib.jack_port_register.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                           ctypes.c_char_p, ctypes.c_ulong,
                                           ctypes.c_uint]
        lib.jack_connect.restype = ctypes.c_int
        lib.jack_connect.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
        lib.jack_port_get_buffer.restype = ctypes.c_void_p
        lib.jack_port_get_buffer.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        lib.jack_activate.restype = ctypes.c_int
        lib.jack_activate.argtypes = [ctypes.c_void_p]
        lib.jack_deactivate.restype = ctypes.c_int
        lib.jack_deactivate.argtypes = [ctypes.c_void_p]
        lib.jack_get_sample_rate.restype = ctypes.c_uint
        lib.jack_get_sample_rate.argtypes = [ctypes.c_void_p]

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

    # -- session surface ------------------------------------------------------
    def set_process_callback(self, client, callback):
        ctype = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_uint, ctypes.c_void_p)
        ref = ctype(callback)
        if self.lib.jack_set_process_callback(client, ref, None):
            raise JackError("No se pudo registrar el callback de proceso JACK.")
        return ref

    def register_port(self, client, name, type_name=JACK_AUDIO_TYPE, flags=0, bufsize=0):
        return self.lib.jack_port_register(client, name.encode(), type_name.encode(),
                                           flags, bufsize)

    def connect(self, client, src_name, dst_name):
        return self.lib.jack_connect(client, src_name.encode(), dst_name.encode()) == 0

    def port_buffer(self, port, nframes):
        """Jack floats in, PCM-core int16 out (clamped)."""
        raw = self.lib.jack_port_get_buffer(port, nframes)
        if not raw:
            raise JackError("El puerto JACK devolvió un buffer vacío.")
        floats = ctypes.cast(raw, ctypes.POINTER(ctypes.c_float * nframes)).contents
        return [max(-32768, min(32767, int(f * 32768))) for f in floats]

    def write_buffer(self, port, samples):
        """PCM-core int16 in, Jack floats out."""
        nframes = len(samples)
        raw = self.lib.jack_port_get_buffer(port, nframes)
        if not raw:
            raise JackError("El puerto JACK devolvió un buffer vacío.")
        buf = ctypes.cast(raw, ctypes.POINTER(ctypes.c_float * nframes)).contents
        pad = (samples + [0] * nframes)[:nframes]
        buf[:] = [s / 32768.0 for s in pad]

    def activate(self, client):
        return self.lib.jack_activate(client) == 0

    def deactivate(self, client):
        self.lib.jack_deactivate(client)

    def sample_rate(self, client):
        return self.lib.jack_get_sample_rate(client)


def _entry(full_name: str) -> dict:
    return {"id": full_name, "name": full_name, "default": False,
            "state": "IDLE", "muted": False, "kind": "audio"}


JACK_AUDIO_TYPE = "32 bit float mono audio"   # jack2 only ships float audio
SAMPLES = 320          # PCM core frame size (16 kHz, matches the Linux bridge)
FRAME_BYTES = SAMPLES * 2
CORE_RATE = 16000
BACKLOG_BYTES = FRAME_BYTES * 8 * 25   # same ceiling as the Linux pump


class Resampler:
    """Linear resampler with one-sample carry and fractional position.

    Converts a continuous stream between ``source_rate`` and ``target_rate``
    across successive ``process`` calls without dropping or duplicating the
    boundary sample.
    """

    def __init__(self, source_rate: int, target_rate: int):
        self.step = source_rate / target_rate
        self.pos = 0.0
        self.hist = []

    def process(self, samples):
        data = self.hist + list(samples)
        out = []
        pos = self.pos
        last = len(data) - 1
        while pos <= last:
            i0 = int(pos)
            frac = pos - i0
            a, b = data[i0], data[min(i0 + 1, last)]
            out.append(int(a + (b - a) * frac))
            pos += self.step
        self.pos = pos - last
        self.hist = [data[-1]] if data else self.hist
        return out


class JackSession:
    """One listen/call session: JACK ports in, PCM core in the middle.

    The process callback moves capture frames through ``Core.route`` (the same
    portable PCM core the Linux bridge uses) and writes playback frames from a
    lock-guarded backlog fed by core output and, when a config is present, by a
    worker thread draining ``LiveProcessor``. Anything uncertain fails the
    session closed: callback errors, backlog overflow and dead servers all end
    the process non-zero.

    With ``echo`` (an ``voxbridge.echo.AcousticFilter``), microphone frames are
    cancelled against the calibrated headphone render reference before they
    reach the core, and every frame written to the phone output feeds the
    reference — the same contract the Linux/Windows/macOS bridges use.
    """

    def __init__(self, server, args, core, rate, echo=None):
        self.server = server
        self.args = args
        self.core = core
        self.rate = rate
        self.echo = echo
        self.listen = bool(args.listen_only)
        self.lock = threading.RLock()
        from voxbridge.microphone import MicrophoneControl
        self.microphone = MicrophoneControl()
        self.error = None
        self.stopped = threading.Event()
        self.cap_ports = []
        self.play_ports = []
        self.cap_res = []
        self.play_res = []
        self.cap_buf = []
        self.play_carry = []
        self.backlog = []
        self.worker = None
        self._callback_ref = None

    # -- setup ---------------------------------------------------------------
    def build(self):
        server = self.server
        client = server.open(VIRTUAL_PREFIX + uuid.uuid4().hex[:12])
        self.client = client
        self._callback_ref = server.set_process_callback(client, self._callback)
        if self.listen:
            specs = [("cap", JACK_PORT_IS_INPUT), ("out", JACK_PORT_IS_OUTPUT)]
        else:
            specs = [("cap_mic", JACK_PORT_IS_INPUT), ("cap_remote", JACK_PORT_IS_INPUT),
                     ("out_call", JACK_PORT_IS_OUTPUT), ("out_phone", JACK_PORT_IS_OUTPUT)]
        for name, flags in specs:
            port = server.register_port(client, name, flags=flags)
            if not port:
                raise JackError("No se pudo registrar el puerto %r en el cliente JACK." % name)
            (self.cap_ports if flags & JACK_PORT_IS_INPUT else self.play_ports).append(port)
        self.cap_names = [server.name(p) for p in self.cap_ports]
        self.play_names = [server.name(p) for p in self.play_ports]
        # Connections need the client activated and take port *names*.
        if not server.activate(client):
            raise JackError("El cliente JACK no pudo activarse.")
        routes = []
        if not self.listen:
            routes.append((self.args.mic, self.cap_names[0]))
        routes.append((self.play_names[0] if self.listen else self.play_names[-1],
                       self.args.headphones))
        for src, dst in routes:
            if not server.connect(client, src, dst):
                raise JackError("No se pudo conectar %r con %r." % (src, dst))
        n = 1 if self.listen else 2
        self.cap_res = [Resampler(self.rate, CORE_RATE) for _ in range(n)]
        self.play_res = [Resampler(CORE_RATE, self.rate) for _ in range(n)]
        self.cap_buf = [[] for _ in range(n)]
        self.play_carry = [[] for _ in range(n)]
        self.backlog = [deque() for _ in range(n)]
        return client

    # -- audio path -----------------------------------------------------------
    def _callback(self, nframes, _arg):
        with self.lock:
            return self._audio_callback(nframes, _arg)

    def _audio_callback(self, nframes, _arg):
        try:
            for ch, port in enumerate(self.cap_ports):
                samples = self.server.port_buffer(port, nframes)
                if ch == 0 and not self.listen and self.microphone.muted:
                    continue
                self.cap_buf[ch].extend(self.cap_res[ch].process(samples))
                while len(self.cap_buf[ch]) >= SAMPLES:
                    chunk = self.cap_buf[ch][:SAMPLES]
                    del self.cap_buf[ch][:SAMPLES]
                    frame = struct.pack("<%dh" % SAMPLES, *chunk)
                    if self.echo is not None and ch == 0:
                        frame = self.echo.capture(frame)
                    out = self.core.route(ch, frame)
                    with self.lock:
                        self.backlog[ch].append(out)
            for ch, port in enumerate(self.play_ports):
                need = -(-int(nframes * CORE_RATE / self.rate) // SAMPLES)  # frames at 16k
                with self.lock:
                    chunk = []
                    while len(chunk) < need and self.backlog[ch]:
                        chunk.append(self.backlog[ch].popleft())
                if self.echo is not None and ch == 1:
                    for frame in chunk:
                        self.echo.rendered(frame)
                samples = self.play_carry[ch] + _frames_to_samples(chunk)
                out = self.play_res[ch].process(samples)
                self.server.write_buffer(port, out[:nframes])
                self.play_carry[ch] = out[nframes:]
            for ch in range(len(self.backlog)):
                with self.lock:
                    size = sum(len(f) for f in self.backlog[ch])
                if size > BACKLOG_BYTES:
                    raise RuntimeError("Synthesized playback backlog; stopping")
        except Exception as exc:  # fail closed: the session ends non-zero
            self.error = exc
            self.stopped.set()
        return 0

    def drain_worker(self, processor):
        self.scratch = [[] for _ in self.backlog]
        while not self.stopped.wait(0.01):
            try:
                with self.lock:
                    for ch, audio in processor.drain():
                        self.scratch[ch].extend(_frames_to_samples([audio]))
                        while len(self.scratch[ch]) >= SAMPLES:
                            frame = struct.pack("<%dh" % SAMPLES, *self.scratch[ch][:SAMPLES])
                            del self.scratch[ch][:SAMPLES]
                            self.backlog[ch].append(frame)
            except Exception as exc:
                self.error = exc
                self.stopped.set()
                return

    # -- lifecycle --------------------------------------------------------------
    def run(self, processor=None):
        server = self.server
        def clear_microphone():
            self.backlog[0].clear()
            self.cap_buf[0].clear()
            self.play_carry[0].clear()
            self.cap_res[0] = Resampler(self.rate, CORE_RATE)
            self.play_res[0] = Resampler(CORE_RATE, self.rate)
            if hasattr(self, "scratch"):
                self.scratch[0].clear()
        if processor is not None:
            self.worker = threading.Thread(target=self.drain_worker, args=(processor,), daemon=True)
            self.worker.start()
        try:
            while not self.stopped.wait(0.1):
                with self.lock:
                    self.microphone.apply(processor, clear_microphone)
        finally:
            server.deactivate(self.client)
            server.close(self.client)
        if self.error is not None:
            raise JackError(str(self.error)) from self.error


def _frames_to_samples(frames):
    out = []
    for frame in frames:
        out.extend(struct.unpack("<%dh" % (len(frame) // 2), frame))
    return out



def start(args, server=None, core=None):
    """Session contract (docs/audio-backends.md §2); fails closed on doubt."""
    listen = bool(args.listen_only)
    if not args.headphones or (not listen and not args.mic):
        raise JackError("Select required physical audio endpoints")
    if (listen and (not args.config or args.mic or args.echo_delay_ms is not None
                    or args.out_mode != "mute"
                    or args.in_mode not in ("translate", "captions", "normalize"))):
        raise JackError("Listening mode requires only a processed input route "
                        "and no microphone or echo filter")
    if args.config:
        if not args.confirm_processed_audio:
            raise JackError("AI processing requires --confirm-processed-audio")
        if ("captions" in (args.out_mode, args.in_mode)
                or "original" in (args.out_mode, args.in_mode)):
            if not args.confirm_original_audio:
                raise JackError("Raw voice routes require --confirm-original-audio")
    elif not args.confirm_original_audio:
        raise JackError("Raw mode requires --confirm-original-audio")
    echo = None
    if args.echo_delay_ms is not None:
        from voxbridge.echo import AcousticFilter
        try:
            echo = AcousticFilter(args.echo_delay_ms)
        except (RuntimeError, ValueError) as exc:
            raise JackError(str(exc)) from exc
    if not 100 <= args.vad_silence_ms <= 1000:
        raise JackError("VAD silence window must be 100–1000 ms")
    if not 160 <= args.max_segment_ms <= 8000:
        raise JackError("Max segment length must be 160–8000 ms")
    server = server or JackServer(load_library())
    devices = discover(server)
    sources = {d["id"] for d in devices["sources"]}
    sinks = {d["id"] for d in devices["sinks"]}
    mic_id = None if listen else args.mic
    if mic_id is not None and (mic_id not in sources or ":monitor" in mic_id):
        raise JackError("Select an explicit non-monitor source for --mic.")
    if args.headphones not in sinks or ":monitor" in args.headphones:
        raise JackError("Select an explicit non-monitor sink for --headphones.")
    probe = server.open(VIRTUAL_PREFIX + "resolve")
    try:
        rate = server.sample_rate(probe)
        mic_port = server.resolve(probe, mic_id) if mic_id else None
        phone_port = server.resolve(probe, args.headphones)
    finally:
        server.close(probe)
    if not phone_port:
        raise JackError("The selected sink disappeared from the JACK graph.")
    if mic_id and not mic_port:
        raise JackError("The selected source disappeared from the JACK graph.")
    if core is None:
        from adapters.linux.bridge import Core
        from voxbridge.runtime import resources
        core = Core(args.library or resources() / "build/libvox_audio.so")
    session = JackSession(server, args, core, rate, echo=echo)
    session.build()
    processor = None
    if args.config:
        from voxbridge.live import LiveProcessor
        from voxbridge.pipeline import Route
        routes = (Route(args.my_language, args.their_language, args.out_mode),
                  Route(args.their_language, args.my_language, args.in_mode, theirs=True))
        processor = LiveProcessor(args.config, args.allow_cloud, routes,
                                  args.vad_threshold, args.show_captions,
                                  args.json_events, silence_ms=args.vad_silence_ms,
                                  stream_captions=args.stream_captions,
                                  max_segment_ms=args.max_segment_ms)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: session.stopped.set())
    print("ACTIVE — " + ("phrase interpretation" if processor else "original audio")
          + ", no app recording. Ctrl+C to stop.", flush=True)
    if args.json_events:
        print("VB_EVENT " + json.dumps({
            "type": "call_routes",
            "microphone": None if listen else session.play_names[0],
            "speaker": session.cap_names[0] if listen else session.cap_names[1],
            "listen_only": listen}), flush=True)
    if not listen:
        print("Call microphone: " + session.play_names[0], flush=True)
    print("Call speaker: " + (session.cap_names[0] if listen else session.cap_names[1]),
          flush=True)
    try:
        session.run(processor)
    finally:
        if processor is not None:
            processor.close()
        if echo is not None:
            echo.close()
        core.close()
    return 0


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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("devices", "start"))
    parser.add_argument("--json-devices", action="store_true")
    parser.add_argument("--listen-only", action="store_true")
    parser.add_argument("--mic")
    parser.add_argument("--headphones")
    parser.add_argument("--confirm-original-audio", action="store_true")
    parser.add_argument("--confirm-processed-audio", action="store_true")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--allow-cloud", action="store_true")
    parser.add_argument("--my-language", choices=("es", "en"), default="es")
    parser.add_argument("--their-language", choices=("es", "en"), default="en")
    parser.add_argument("--out-mode", choices=("original", "captions", "translate",
                                               "normalize", "mute"), default="translate")
    parser.add_argument("--in-mode", choices=("original", "captions", "translate",
                                              "normalize", "mute"), default="translate")
    parser.add_argument("--echo-delay-ms", type=int)
    parser.add_argument("--vad-threshold", type=int, default=350)
    parser.add_argument("--vad-silence-ms", type=int, default=400,
                        help="Trailing silence that closes a phrase (100-1000 ms)")
    parser.add_argument("--max-segment-ms", type=int, default=4000,
                        help="Maximum phrase length before a forced cut (160-8000 ms)")
    parser.add_argument("--stream-captions", action="store_true",
                        help="Emit live partial transcripts while a phrase is still being spoken")
    parser.add_argument("--show-captions", action="store_true")
    parser.add_argument("--json-events", action="store_true")
    parser.add_argument("--library", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "devices":
            if not args.json_devices:
                print("devices requiere --json-devices", file=sys.stderr)
                return 2
            print(json.dumps(discover()))
            return 0
        return start(args)
    except (JackError, OSError, ValueError, RuntimeError,
            subprocess.SubprocessError) as exc:
        print("VoxBridge:", exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
