"""Run actual frozen binary with a private temporary data directory and no source cwd."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import sys
import wave
from urllib.request import Request, urlopen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--window", action="store_true", help="also load Studio in the native window")
    parser.add_argument("--clone", action="store_true",
                        help="also import the NeuTTS clone stack (clone installer variant)")
    args = parser.parse_args()
    exe = args.binary.resolve()
    with tempfile.TemporaryDirectory(prefix="voxbridge-release-") as directory:
        env = dict(os.environ, VOXBRIDGE_DATA_DIR=str(Path(directory) / "data"))
        def run(*argv):
            subprocess.run([str(exe), *argv], env=env, cwd=directory, check=True, timeout=180)
        run("--help")
        run("--vb-run", "voxbridge", "--help")
        run("--vb-run", "scripts.check_model_stack", "--runtime-smoke")
        if args.clone:
            run("--vb-run", "scripts.check_clone_stack")
        run("--install-models", "--help")
        run("--vb-run", "ctranslate2.converters.opus_mt", "--help")
        run("--vb-run", "voxbridge.signaling", "--help")
        adapter = ("windows" if os.name == "nt" else "macos" if sys.platform == "darwin" else "linux")
        run("--vb-run", f"adapters.{adapter}.bridge", "--help")
        assert (Path(directory) / "data/configs/installed.example.json").is_file()
        if adapter == "linux":
            out = Path(directory) / "smoke.wav"
            run("--vb-run", "voxbridge", "speak", "--config",
                str(Path(directory) / "data/configs/flite-en.json"),
                "--text", "VoxBridge compiled audio smoke.", "--target", "en", "--output", str(out))
            with wave.open(str(out)) as audio:
                assert audio.getframerate() == 16000 and audio.getnframes() > 0
        # Launch real server, request real UI and authenticated status.
        server = subprocess.Popen([str(exe), "--no-browser"], env=env, cwd=directory,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            import queue
            import threading
            lines = queue.Queue()
            def reader():
                for line in server.stdout:
                    lines.put(line)
                lines.put(None)
            thread = threading.Thread(target=reader, daemon=True); thread.start()
            for _ in range(120):
                line = lines.get(timeout=120)
                if line is None:
                    raise RuntimeError("Frozen Studio exited before startup")
                if line.startswith("VoxBridge Studio: "):
                    addr, token = line.strip().split(": ", 1)[1].split("#", 1)
                    break
            else:
                raise RuntimeError("Frozen Studio did not start")
            if args.window:
                subprocess.run([str(exe), "--vb-run", "voxbridge.desktop_window", "--check"], env=env,
                               cwd=directory, input=f"{addr}#{token}\n", text=True, check=True, timeout=180)
            with urlopen(addr, timeout=10) as response:
                assert b"VoxBridge" in response.read()
            with urlopen(Request(addr + "api/status", headers={"X-VoxBridge-Token": token}), timeout=10) as response:
                assert json.load(response)["status"] == "idle"
        finally:
            if os.name == "nt":
                # A one-file build runs Studio in a child of the bootloader; it would keep stdout open.
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(server.pid)], check=False, capture_output=True)
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill(); server.wait()
            server.stdout.close()
    print("Frozen executable, model imports, child dispatch and authenticated Studio smoke passed")


if __name__ == "__main__":
    main()
