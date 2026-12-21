"""Native window for the desktop Studio, and console handling on Windows.

The window runs in its own process: a missing or broken system web engine then
ends only that process, and Studio falls back to the browser.
"""
import argparse
import importlib.util
import os
import subprocess
import sys

from .runtime import resources

CREATE_NO_WINDOW = 0x08000000


def chromium_flags():
    """QtWebEngine's GPU path blanks the native window on some drivers (its
    Vulkan compositor returns null textures); software rendering keeps the
    window usable. An explicit user setting wins."""
    return os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")


def available():
    return importlib.util.find_spec("webview") is not None


def detach_console(arguments):
    """Relaunch without a console window when Windows created one just for us.

    The executable stays a console program so command line use, piped child
    processes and CTRL_BREAK keep working; CREATE_NO_WINDOW gives the relaunched
    copy (and its children) a console that has no window.
    """
    if sys.platform != "win32" or not getattr(sys, "frozen", False) or arguments:
        return False
    if os.environ.pop("VOXBRIDGE_DETACHED", None):
        return False
    import ctypes
    attached = ctypes.windll.kernel32.GetConsoleProcessList((ctypes.c_uint32 * 4)(), 4)
    # A one-file build has its bootloader process on the console too.
    onefile = os.path.dirname(sys.executable) not in str(resources())
    if attached > (2 if onefile else 1):
        return False  # started from a terminal: keep its output
    env = dict(os.environ, VOXBRIDGE_DETACHED="1", PYINSTALLER_RESET_ENVIRONMENT="1")
    subprocess.Popen([sys.executable], env=env, creationflags=CREATE_NO_WINDOW, close_fds=True)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="load the page, verify it and close (release smoke test)")
    args = parser.parse_args()
    # Read from stdin: the URL carries the session token, which argv would expose.
    url = sys.stdin.readline().strip()
    if not url.startswith("http://127.0.0.1:"):
        parser.error("expected the local Studio URL on standard input")
    chromium_flags()
    import webview
    webview.settings["ALLOW_DOWNLOADS"] = True
    window = webview.create_window("VoxBridge", url, width=1200, height=820, min_size=(480, 600),
                                   background_color="#061226", text_select=True)
    result = []

    def check():
        # Studio's CSP forbids evaluate_js, so only the load itself is verified here.
        try:
            if window.events.loaded.wait(60):
                result.append(window.get_current_url())
        finally:
            window.destroy()

    options = {}
    if sys.platform.startswith("linux"):
        options = {"gui": "qt", "icon": str(resources() / "voxbridge/ui/favicon.svg")}
    webview.start(check if args.check else None, **options)
    if args.check and not (result and str(result[0]).startswith(url.split("#")[0])):
        raise SystemExit("The native window did not load Studio")


if __name__ == "__main__":
    main()
