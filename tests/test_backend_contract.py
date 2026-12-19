"""Backend conformance suite for the VoxBridge audio seam.

Any audio backend (shipped or external) must satisfy the contract documented
in docs/audio-backends.md. `run_conformance()` and `assert_device_schema()`
are the reusable harness; the shipped Linux PipeWire-Pulse adapter exercises
them here so the contract never rots.
"""
import json
import subprocess
import sys
import unittest

from voxbridge.studio import ROOT, BACKENDS, LIVE_SUPPORTED, child_command, list_devices

DEVICE_FIELDS = {"id": str, "name": str, "default": bool, "state": str,
                 "muted": bool, "kind": str}
PLACEHOLDER_NAMES = {"", "(null)", "null", "n/a", "none"}


def assert_device_schema(devices):
    """Validate the discovery JSON contract (docs/audio-backends.md §1)."""
    assert isinstance(devices, dict), devices
    assert {"sources", "sinks"} <= set(devices), devices.keys()
    for group in ("sources", "sinks"):
        entries = devices[group]
        assert isinstance(entries, list), group
        seen = set()
        for dev in entries:
            for field, kind in DEVICE_FIELDS.items():
                assert field in dev, (group, dev)
                assert isinstance(dev[field], kind), (group, dev, field)
            assert dev["kind"] in ("audio", "bluetooth"), dev
            assert dev["state"] in ("RUNNING", "IDLE", "SUSPENDED"), dev
            assert dev["id"] and dev["id"] not in seen, dev
            seen.add(dev["id"])
            assert not dev["id"].startswith("voxbridge_"), dev
            assert dev["name"].strip().lower() not in PLACEHOLDER_NAMES, dev
            if group == "sources":
                assert not dev["id"].endswith(".monitor"), dev


def run_conformance(cmd, cwd=ROOT):
    """Discovery conformance for a backend CLI; raises on any violation."""
    result = subprocess.run([*cmd, "devices", "--json-devices"], cwd=cwd,
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert_device_schema(json.loads(result.stdout))


class BackendContractTest(unittest.TestCase):
    def test_backends_are_declared_for_supported_platforms(self):
        self.assertEqual(set(BACKENDS), {"linux", "darwin", "win32"})

    @unittest.skipUnless(LIVE_SUPPORTED, "no live audio platform")
    def test_linux_adapter_satisfies_the_documented_schema(self):
        assert_device_schema(list_devices())

    @unittest.skipUnless(sys.platform.startswith("linux") and LIVE_SUPPORTED,
                         "linux adapter unavailable")
    def test_run_conformance_against_the_linux_bridge(self):
        run_conformance(child_command("adapters.linux.bridge"))


if __name__ == "__main__":
    unittest.main()