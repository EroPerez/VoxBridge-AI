"""Headless Chromium smoke against the actual local Studio HTTP server."""
from pathlib import Path
import sys
import threading
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from voxbridge.studio import Server
from playwright.sync_api import sync_playwright


def main():
    server = Server()
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            desktop = browser.new_page(viewport={"width":1440,"height":920})
            errors = []
            desktop.on("pageerror", lambda error: errors.append(str(error)))
            url = server.origin + "/#" + server.token
            desktop.goto(url)
            desktop.wait_for_function("document.querySelector('#platform').textContent !== 'Local'")
            assert desktop.locator("#inMode").input_value() == "translate"
            desktop.locator("#inMode").select_option("captions")
            assert desktop.locator("#route-consent").is_visible()
            desktop.locator("#inMode").select_option("translate")
            assert not desktop.locator("#route-consent").is_visible()
            # Inject session events into the server to exercise the real UI render path,
            # without claiming that browser automation has a physical microphone.
            prefix="voxbridge_"+"a"*32
            with server.session.lock:
                server.session.status="active"
                server.session.levels=[4096,0]
                server.session.call_routes={"microphone":prefix+"_microphone.monitor","speaker":prefix+"_call_audio"}
                server.session.append("caption",channel=0,original="Hola",translated="Hello")
            desktop.locator("#call-routes").wait_for(state="visible")
            assert desktop.locator("#call-route-mic").inner_text()==prefix+"_microphone.monitor"
            assert desktop.locator("#mic-level").evaluate("(m)=>m.value")==4096
            assert desktop.locator("#transcript").get_by_text("Hello",exact=True).is_visible()
            with server.session.lock:
                server.session.status="idle"
                server.session.events.clear()
            desktop.locator("#mine").wait_for(state="visible")
            desktop.wait_for_function("!document.querySelector('#mine').disabled")
            desktop.locator("#mine").select_option("en")
            assert desktop.locator("#outMode").input_value() == "normalize"
            desktop.locator('[data-tab="practice"]').click()
            desktop.locator("#practice-config").select_option("flite-en")
            desktop.locator("#practice-text").fill("I have no blockers today.")
            desktop.locator("#practice-run").click()
            desktop.locator("#practice-audio").wait_for(state="visible", timeout=30000)
            desktop.wait_for_function("document.querySelector('#practice-audio').readyState >= 2")
            assert desktop.locator("#practice-audio").evaluate("(a)=>a.duration") > 0.5
            desktop.locator('[data-tab="settings"]').click()
            assert desktop.locator("#settings").is_visible()
            desktop.locator('[data-tab="live"]').click()
            assert desktop.evaluate("document.documentElement.scrollWidth <= innerWidth")
            mobile = browser.new_page(viewport={"width":390,"height":844}, is_mobile=True, has_touch=True)
            mobile.goto(url)
            mobile.wait_for_function("document.querySelector('#platform').textContent !== 'Local'")
            assert mobile.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        worker.join()
    print("Studio browser smoke passed")


if __name__ == "__main__":
    main()
