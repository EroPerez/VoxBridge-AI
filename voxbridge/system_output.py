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
        self.pulse.command("set-default-sink", name)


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
                "(requirements-windows.txt) y valida la salida predeterminada "
                "en hardware real antes de usar esta función."
            ) from exc
        try:
            from pycaw.pycaw import DATAFLOW_RENDER, DEVICE_STATE_ACTIVE
        except ImportError:  # pragma: no cover - older pycaw versions
            DATAFLOW_RENDER, DEVICE_STATE_ACTIVE = 0, 1
        self.utilities = AudioUtilities
        self.policy_iid = IAudioPolicyConfig._iid_
        self.flow = DATAFLOW_RENDER
        self.state = DEVICE_STATE_ACTIVE

    def _endpoints(self):
        try:
            return list(self.utilities.EnumerateAudioDevices(self.flow, self.state))
        except AttributeError as exc:  # pragma: no cover - hardware-bound path
            raise OutputUnavailable(
                "La versión de pycaw instalada no expone la enumeración de "
                "endpoints; se requiere validación en hardware real (F1-02)."
            ) from exc

    def _endpoint(self, name: str):
        for device in self._endpoints():
            if getattr(device, "id", "") == name:
                return device
        raise ValueError("La salida indicada no existe en Windows.")

    def current(self) -> str:
        return str(self.utilities.GetSpeakers().id)

    def verify(self, name: str, virtual: bool = False) -> None:
        self._endpoint(name)

    def set_default(self, name: str) -> None:
        device = self._endpoint(name)
        policy = device.Activate(self.policy_iid, self.CLSCTX_ALL, None)
        policy.SetDefaultEndpoint(name, self.flow, self.CLSCTX_ALL)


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
                "(requirements-macos.txt) y valida la salida predeterminada "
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
        return {"available": False, "reason": "Plataforma sin control de salida del sistema."}
    if not any(sys.platform.startswith(v) for v in VALIDATED):
        return {
            "available": False,
            "reason": "Experimental en %s: pendiente de validación en hardware real." % sys.platform,
        }
    try:
        controller()
    except Exception as exc:
        return {"available": False, "reason": str(exc)}
    return {"available": True, "reason": ""}