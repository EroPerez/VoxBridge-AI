"""Studio microphone controls and history guidance, using synthetic child IPC."""
import os
from pathlib import Path
import subprocess
import sys
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from playwright.sync_api import sync_playwright, expect
from voxbridge.studio import Server


def main():
    captures = ROOT / ".impeccable/review"
    captures.mkdir(parents=True, exist_ok=True)
    with patch("voxbridge.studio.list_devices", return_value={"sources": [], "sinks": []}):
        server = Server()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        session = server.session
        child = subprocess.Popen([sys.executable, "-u", "-c",
            "import time\nfrom voxbridge.microphone import MicrophoneControl\n"
            "c=MicrophoneControl()\nprint('ACTIVE: synthetic control test',flush=True)\n"
            "while True:\n c.apply(None,lambda:None)\n time.sleep(.01)\n"],
            cwd=ROOT, env=dict(os.environ, VOXBRIDGE_SESSION_CONTROL="1"),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        session.child = child
        session.status = "active"
        session.operation = "start"
        session.session_mode = "call"
        session.mobile_id = "synthetic-browser-session"
        reader = threading.Thread(target=session.read, args=(child,), daemon=True)
        reader.start()
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page(viewport={"width": 1440, "height": 1000}, locale="es-ES")
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(server.origin + "/#" + server.token)
                button = page.locator("#microphone-toggle")
                expect(button).to_be_visible()
                expect(button).to_be_enabled()
                assert button.inner_text() == ""
                button.click()
                expect(button).to_have_attribute("aria-pressed", "true")
                expect(button).to_have_attribute("aria-label", "Mi micrófono")
                expect(page.locator("#mic-chip")).to_be_visible()
                assert session.microphone_muted
                page.locator(".session").screenshot(path=str(captures/"studio-microphone-desktop.png"))
                for width in (320, 390):
                    page.set_viewport_size({"width": width, "height": 844})
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                button.scroll_into_view_if_needed()
                page.locator(".session").screenshot(path=str(captures/"studio-microphone-mobile.png"))
                page.route("**/api/session-microphone", lambda route: route.fulfill(
                    status=400, content_type="application/json",
                    body='{"error":"Error sintético de confirmación"}'))
                button.click()
                expect(page.locator("#microphone-error")).to_be_visible()
                expect(button).to_have_attribute("aria-pressed", "true")
                page.unroute("**/api/session-microphone")
                expect(button).to_be_enabled()
                button.click()
                expect(button).to_have_attribute("aria-pressed", "false")
                assert not session.microphone_muted
                page.locator('[data-tab="history"]').click()
                expect(page.locator("#history-location")).to_contain_text("meetings.sqlite")
                expect(page.locator(".history-guide")).to_contain_text("no el audio")
                page.screenshot(path=str(captures/"history-mobile.png"), full_page=True)
                page.set_viewport_size({"width": 1440, "height": 1000})
                page.screenshot(path=str(captures/"history-desktop.png"), full_page=True)
                page.locator("#history-prepare").click()
                expect(page.locator("#live")).to_be_visible()
                assert not page.locator("#record").is_checked()
                with session.lock:
                    session.session_mode = "listen"
                expect(page.locator("#microphone-control")).to_be_hidden()
                assert not errors, errors
                browser.close()
        finally:
            child.terminate()
            child.wait(timeout=5)
            reader.join(5)
            server.shutdown()
            server.server_close()
    print("Studio microphone IPC, error states, responsive UI and history guidance passed")


if __name__ == "__main__":
    main()
