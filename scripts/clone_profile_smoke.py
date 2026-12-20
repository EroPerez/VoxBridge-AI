"""Exercise Studio profile deletion in a disposable install with Playwright."""
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from voxbridge import model_studio, studio


def check(page, server, root, sample):
    page.goto(server.origin + "/#" + server.token)
    page.click("[data-tab=models]")
    page.click("[data-stage=clone]")
    delete = page.get_by_role("button", name="Eliminar perfil clone-prueba", exact=True)
    delete.wait_for()
    for width in (1440, 390, 320):
        page.set_viewport_size({"width": width, "height": 880})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    delete.click()
    page.click("#consent-cancel")
    assert (root / "configs/clone-prueba.json").exists()
    delete.press("Enter")
    with page.expect_response("**/api/clone-profile-delete") as response:
        page.click("#consent-accept")
    assert response.value.ok
    page.locator("#clone-feedback").wait_for()
    assert page.locator(".clone-delete").count() == 1
    assert not page.locator('option[value="clone-prueba"]').count()
    assert page.input_value("#config") == "installed.example"
    assert sample.read_bytes() == b"RIFFsample"
    assert (root / "configs/clone-segunda.json").is_file()
    saved = (root / ".studio-preferences.json").read_text()
    assert "clone-prueba" not in saved and "clone-segunda" in saved
    page.reload()
    page.click("[data-tab=models]")
    page.click("[data-stage=clone]")
    page.locator(".clone-delete").wait_for()
    assert page.locator(".clone-delete").count() == 1


def main():
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as pw:
        root = Path(folder)
        configs = root / "configs"
        configs.mkdir()
        shutil.copy(ROOT / "configs/installed.example.json", configs)
        sample = root / "sample.wav"
        sample.write_bytes(b"RIFFsample")
        for name in ("prueba", "segunda"):
            model_studio.create_clone_profile(root, dict(name=name, reference=str(sample), consent=True))
        catalog = {p.stem: str(p.relative_to(root)) for p in configs.glob("*.json")}
        model_studio.preferences(root, catalog, dict(call="clone-prueba", listenVoice="clone-prueba",
                                                  fileTranslation="clone-prueba", fileVoice="clone-segunda"))
        with patch.multiple(studio, ROOT=root, CONFIGS=catalog, list_devices=lambda: dict(sinks=[], sources=[])):
            server = studio.Server()
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                browser = pw.chromium.launch()
                check(browser.new_page(), server, root, sample)
                browser.close()
            finally:
                server.shutdown()
                server.server_close()
                worker.join()


if __name__ == "__main__":
    main()
