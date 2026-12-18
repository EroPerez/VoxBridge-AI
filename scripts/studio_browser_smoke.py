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
