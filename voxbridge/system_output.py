"""Temporally steer the OS default output for active listen sessions.

Platform adapters, all fail-closed (product principle: never degrade silently):

- **Linux** — PipeWire-Pulse/PulseAudio through ``pactl``. Supported today.
- **Windows** — WASAPI default endpoint through ``pycaw``. Experimental:
  requires real-hardware validation (backlog F1-02) before Studio offers it.
- **macOS** — CoreAudio default output device through pyobjc. Experimental:
  requires real-hardware validation and an approved virtual endpoint
  (backlog F1-03) before Studio offers it.

``capability()`` drives the UI gate; ``controller()`` builds the adapter and
raises :class:`OutputUnavailable` with actionable guidance when the platform
libraries are missing. The listening-session gates in ``Session`` remain the
ultimate restriction: this module only changes the system default output of a
session that is already running.
"""
from __future__ import annotations

import sys
import time


class OutputUnavailable(RuntimeError):
    """The platform cannot control the system default output right now."""


class DefaultOutput:
    """Contract: read, verify and set the system default output device."""

    platform = "unknown"

    def current(self) -> str:
        raise NotImplementedError

    def verify(self, name: str, virtual: bool = False) -> None:
        """Raise ValueError when *name* is not a valid endpoint here.

        ``virtual=True`` marks the session's own VoxBridge endpoint, which the
        Linux bridge only accepts through the index lookup.
        """
        raise NotImplementedError

    def set_default(self, name: str) -> None:
        raise NotImplementedError

    # Per-application routing: move only a chosen app (the meeting client) to
    # the session endpoints instead of changing the system defaults.
    supports_apps = False

    def apps(self) -> list:
        raise OutputUnavailable("El enrutamiento por aplicación no está disponible aquí.")

    def move_app(self, app: str, sink: str, source: str) -> list:
        raise OutputUnavailable("El enrutamiento por aplicación no está disponible aquí.")

    def restore_apps(self, moved: list) -> None:
        raise OutputUnavailable("El enrutamiento por aplicación no está disponible aquí.")

    # Default *input* (microphone). Call sessions need both directions so the
    # meeting app talks to VoxBridge without hand-picking devices.
    supports_input = False

    def current_input(self) -> str:
        raise OutputUnavailable("El control de la entrada predeterminada no está disponible aquí.")

    def verify_input(self, name: str, virtual: bool = False) -> None:
        raise OutputUnavailable("El control de la entrada predeterminada no está disponible aquí.")

    def set_default_input(self, name: str) -> None:
        raise OutputUnavailable("El control de la entrada predeterminada no está disponible aquí.")


class LinuxOutput(DefaultOutput):
    """PipeWire-Pulse/PulseAudio default sink via pactl (supported)."""

    platform = "linux"

    def __init__(self):
        # Imported at call time so tests can patch the bridge module.
        from adapters.linux.bridge import Pulse, local_server

        self.pulse = Pulse(local_server())

    def current(self) -> str:
        return self.pulse.command("get-default-sink").strip()

    def verify(self, name: str, virtual: bool = False) -> None:
        if virtual:
            self.pulse.index("sinks", name)
        else:
            self.pulse.device("sinks", name)

    def set_default(self, name: str) -> None:
        self._set_default("sink", name)

    def _set_default(self, kind: str, name: str) -> None:
        # pactl acknowledges the request before WirePlumber publishes the new
        # default. Wait for readback, including on restoration, rather than
        # interpreting the old value as a rejected change.
        self.pulse.command("set-default-" + kind, name)
        deadline = time.monotonic() + 2.0
        while self.pulse.command("get-default-" + kind).strip() != name:
            if time.monotonic() >= deadline:
                label = "micrófono" if kind == "source" else "salida"
                raise OutputUnavailable("El sistema no confirmó el cambio de " + label + ".")
            time.sleep(.05)

    supports_input = True
    supports_apps = True

    @staticmethod
    def _app_name(stream):
        props = stream.get("properties") or {}
        name = " ".join(str(props.get("application.name") or "").split())[:80]
        if (not name or name == "VoxBridge"
                or str(props.get("media.name", "")).startswith("voxbridge_")):
            return ""
        return name

    def apps(self) -> list:
        found = {}
        for kind, key in (("sink-inputs", "playback"), ("source-outputs", "capture")):
            for stream in self.pulse.listing(kind):
                name = self._app_name(stream)
                if name:
                    found.setdefault(name, {"name": name, "playback": 0, "capture": 0})[key] += 1
        return sorted(found.values(), key=lambda a: a["name"].lower())

    def move_app(self, app: str, sink: str, source: str) -> list:
        """Move *app*'s streams to the session endpoints; return what moved, for restore."""
        if not app or len(app) > 80:
            raise ValueError("Selecciona una aplicación.")
        moved = []
        plan = (("sink-inputs", "move-sink-input", "sink", "sinks", sink),
                ("source-outputs", "move-source-output", "source", "sources", source))
        try:
            for kind, command, field, group, destination in plan:
                dest_index = self.pulse.index(group, destination)
                for stream in self.pulse.listing(kind):
                    if self._app_name(stream) != app or stream.get(field) in (dest_index, str(dest_index)):
                        continue
                    self.pulse.command(command, str(stream["index"]), destination)
                    moved.append((kind, stream["index"], dest_index, stream.get(field)))
        except BaseException:
            self.restore_apps(moved)
            raise
        return moved

    def restore_apps(self, moved: list) -> None:
        errors = []
        for kind, index, dest_index, previous in moved:
            command, field = (("move-sink-input", "sink") if kind == "sink-inputs"
                              else ("move-source-output", "source"))
            try:
                live = [s for s in self.pulse.listing(kind) if s.get("index") == index]
                # Streams that vanished or that the user moved again are left alone.
                if live and live[0].get(field) in (dest_index, str(dest_index)):
                    self.pulse.command(command, str(index), str(previous))
            except Exception as exc:
                errors.append(exc)
        if errors:
            raise RuntimeError("No se pudo devolver la aplicación a sus dispositivos.")

    def current_input(self) -> str:
        return self.pulse.command("get-default-source").strip()

    def verify_input(self, name: str, virtual: bool = False) -> None:
        # Exactly one source must carry this name. The session's own endpoint
        # is a remapped source, which the physical-device lookup rejects.
        self.pulse.index("sources", name)

    def set_default_input(self, name: str) -> None:
        self._set_default("source", name)


class WindowsOutput(DefaultOutput):
    """WASAPI default render endpoint via pycaw (experimental, F1-02)."""

    platform = "windows"
    CLSCTX_ALL = 23  # CLSCTX_ALL from the Windows SDK.

    def __init__(self):
        try:
            from pycaw.pycaw import AudioUtilities, IAudioPolicyConfig
        except ImportError as exc:  # pragma: no cover - hardware-bound path
            raise OutputUnavailable(
                "Windows: instala las dependencias de audio "
                "(locks/windows.txt) y valida la salida predeterminada "
                "en hardware real antes de usar esta función."
            ) from exc
        try:
            from pycaw.pycaw import DATAFLOW_RENDER, DEVICE_STATE_ACTIVE
        except ImportError:  # pragma: no cover - older pycaw versions
            DATAFLOW_RENDER, DEVICE_STATE_ACTIVE = 0, 1
        self.utilities = AudioUtilities
        self.policy_iid = IAudioPolicyConfig._iid_
        self.flow = DATAFLOW_RENDER
        self.capture_flow = 1  # EDataFlow.eCapture
        self.state = DEVICE_STATE_ACTIVE

    supports_input = True

    def _endpoints(self, flow=None):
        try:
            return list(self.utilities.EnumerateAudioDevices(self.flow if flow is None else flow, self.state))
        except AttributeError as exc:  # pragma: no cover - hardware-bound path
            raise OutputUnavailable(
                "La versión de pycaw instalada no expone la enumeración de "
                "endpoints; se requiere validación en hardware real (F1-02)."
            ) from exc

    def _endpoint(self, name: str, flow=None):
        for device in self._endpoints(flow):
            if getattr(device, "id", "") == name:
                return device
        raise ValueError("El dispositivo indicado no existe en Windows.")

    def current(self) -> str:
        return str(self.utilities.GetSpeakers().id)

    def verify(self, name: str, virtual: bool = False) -> None:
        self._endpoint(name)

    def set_default(self, name: str) -> None:
        device = self._endpoint(name)
        policy = device.Activate(self.policy_iid, self.CLSCTX_ALL, None)
        policy.SetDefaultEndpoint(name, self.flow, self.CLSCTX_ALL)

    def current_input(self) -> str:  # pragma: no cover - hardware-bound path
        return str(self.utilities.GetMicrophone().id)

    def verify_input(self, name: str, virtual: bool = False) -> None:
        self._endpoint(name, self.capture_flow)

    def set_default_input(self, name: str) -> None:  # pragma: no cover - hardware-bound path
        device = self._endpoint(name, self.capture_flow)
        policy = device.Activate(self.policy_iid, self.CLSCTX_ALL, None)
        policy.SetDefaultEndpoint(name, self.capture_flow, self.CLSCTX_ALL)


class MacOutput(DefaultOutput):
    """CoreAudio default output device via pyobjc (experimental, F1-03)."""

    platform = "macos"

    def __init__(self):
        try:
            from CoreAudio import (  # pragma: no cover - hardware-bound path
                AudioObjectGetPropertyData,
                AudioObjectPropertyAddress,
                AudioObjectSetPropertyData,
                kAudioObjectPropertyScopeGlobal,
                kAudioObjectSystemObject,
            )
        except ImportError as exc:
            raise OutputUnavailable(
                "macOS: instala las dependencias de audio "
                "(locks/macos.txt) y valida la salida predeterminada "
                "en hardware real con un endpoint virtual aprobado (F1-03)."
            ) from exc
        self.get = AudioObjectGetPropertyData
        self.set = AudioObjectSetPropertyData
        self.address = AudioObjectPropertyAddress
        self.scope = kAudioObjectPropertyScopeGlobal
        self.system = kAudioObjectSystemObject
        # kAudioHardwarePropertyDefaultOutputDevice ('dhlc') and
        # kAudioHardwarePropertyDevices ('dfps') / kAudioObjectPropertyName
        # ('lnam') as four-character codes, with the SDK constants when present.
        self.sel_default = self._sel("dhlc", "kAudioHardwarePropertyDefaultOutputDevice")
        self.sel_default_in = self._sel("dIn ", "kAudioHardwarePropertyDefaultInputDevice")
        self.sel_devices = self._sel("dfps", "kAudioHardwarePropertyDevices")
        self.sel_name = self._sel("lnam", "kAudioObjectPropertyName")

    @staticmethod
    def _sel(fourcc: str, constant: str) -> int:
        try:
            import CoreAudio

            return int(getattr(CoreAudio, constant))
        except (ImportError, AttributeError):
            return int.from_bytes(fourcc.encode(), "big")

    def _get_uint(self, obj_id: int, selector: int) -> int:
        import ctypes

        addr = self.address(mSelector=selector, mScope=self.scope, mElement=0)
        value = ctypes.c_uint32(0)
        size = ctypes.c_uint32(ctypes.sizeof(value))
        self.get(obj_id, ctypes.byref(addr), 0, None, ctypes.byref(size), ctypes.byref(value))
        return int(value.value)

    def current(self) -> str:
        return str(self._get_uint(self.system, self.sel_default))

    def _devices(self):
        import ctypes

        addr = self.address(mSelector=self.sel_devices, mScope=self.scope, mElement=0)
        probe = ctypes.c_uint32(0)
        size = ctypes.c_uint32(0)
        self.get(self.system, ctypes.byref(addr), 0, None, ctypes.byref(size), ctypes.byref(probe))
        if not size.value:
            return []
        count = size.value // 4
        buffer = (ctypes.c_uint32 * count)()
        size = ctypes.c_uint32(size.value)
        self.get(self.system, ctypes.byref(addr), 0, None, ctypes.byref(size), buffer)
        return list(buffer)

    def verify(self, name: str, virtual: bool = False) -> None:
        for device_id in self._devices():
            if str(device_id) == name:
                return
        raise ValueError("La salida indicada no existe en macOS.")

    def set_default(self, name: str) -> None:
        import ctypes

        try:
            device_id = int(name)
        except ValueError as exc:
            raise ValueError("La salida indicada no existe en macOS.") from exc
        if device_id not in self._devices():
            raise ValueError("La salida indicada no existe en macOS.")
        addr = self.address(mSelector=self.sel_default, mScope=self.scope, mElement=0)
        value = ctypes.c_uint32(device_id)
        size = ctypes.c_uint32(ctypes.sizeof(value))
        self.set(self.system, ctypes.byref(addr), 0, None, size, ctypes.byref(value))

    supports_input = True

    def current_input(self) -> str:  # pragma: no cover - hardware-bound path
        return str(self._get_uint(self.system, self.sel_default_in))

    def verify_input(self, name: str, virtual: bool = False) -> None:
        self.verify(name, virtual)

    def set_default_input(self, name: str) -> None:  # pragma: no cover - hardware-bound path
        import ctypes

        try:
            device_id = int(name)
        except ValueError as exc:
            raise ValueError("El dispositivo indicado no existe en macOS.") from exc
        if device_id not in self._devices():
            raise ValueError("El dispositivo indicado no existe en macOS.")
        addr = self.address(mSelector=self.sel_default_in, mScope=self.scope, mElement=0)
        value = ctypes.c_uint32(device_id)
        size = ctypes.c_uint32(ctypes.sizeof(value))
        self.set(self.system, ctypes.byref(addr), 0, None, size, ctypes.byref(value))


_ADAPTERS = {"linux": LinuxOutput, "win32": WindowsOutput, "darwin": MacOutput}
# Platforms whose adapter is validated and offered in Studio. Windows and
# macOS join this tuple only after real-hardware validation (F1-02/F1-03).
VALIDATED = ("linux",)


def controller() -> DefaultOutput:
    """Build the platform adapter; raise OutputUnavailable when unready."""
    for prefix, adapter in _ADAPTERS.items():
        if sys.platform.startswith(prefix):
            return adapter()
    raise OutputUnavailable("Esta plataforma no tiene control de salida del sistema.")


def capability() -> dict:
    """Report {available, reason} for the UI; fail closed off validated platforms."""
    adapter = next((a for p, a in _ADAPTERS.items() if sys.platform.startswith(p)), None)
    if adapter is None:
        return {"available": False, "input": False, "apps": False, "reason": "Plataforma sin control de salida del sistema."}
    if not any(sys.platform.startswith(v) for v in VALIDATED):
        return {
            "available": False,
            "input": False,
            "apps": False,
            "reason": "Experimental en %s: pendiente de validación en hardware real." % sys.platform,
        }
    try:
        adapter_ready = controller()
    except Exception as exc:
        return {"available": False, "input": False, "apps": False, "reason": str(exc)}
    return {"available": True, "input": bool(adapter_ready.supports_input),
            "apps": bool(adapter_ready.supports_apps), "reason": ""}
