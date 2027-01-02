"""Headless Chromium smoke against the actual local Studio HTTP server."""
from pathlib import Path
import sys
import argparse
import io
import wave
import threading
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from voxbridge.studio import Server
from voxbridge.model_studio import preferences
from playwright.sync_api import sync_playwright
from unittest.mock import patch


def main(screenshots=None):
    def capture(page, name):
        if screenshots:
            screenshots.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(screenshots / (name + ".png")), full_page=True, animations="disabled")

    def check_practice_layout(page, stacked):
        cards = page.locator("#practice article")
        assert cards.count() == 2
        first, second = [cards.nth(i).bounding_box() for i in range(2)]
        if stacked:
            assert second["y"] - first["y"] - first["height"] >= 15.9
        else:
            assert second["x"] - first["x"] - first["width"] >= 15.9
            assert abs(first["height"] - second["height"]) < 1
            assert abs(first["y"] - second["y"]) < 1
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    def wait_for(page, expression, arg=None):
        # wait_for_function evaluates strings in the page, which the CSP (rightly) blocks.
        for _ in range(300):
            if page.evaluate(expression, arg):
                return
            page.wait_for_timeout(100)
        raise AssertionError("Timed out waiting for: " + expression)

    fixture={"sources":[{"id":"alsa_input.test","name":"Micrófono integrado","default":True,"state":"RUNNING"},
                        {"id":"bluez_input.00:11:22:33:44:55","name":"Auriculares","kind":"bluetooth","muted":True,"state":"SUSPENDED"}],
             "sinks":[{"id":"alsa_output.test","name":"Altavoces","default":True}]}
    # Device metadata is injected; the actual HTTP/UI path is exercised without
    # requiring an audio server on the CI runner.
    devices=patch("voxbridge.studio.list_devices",return_value=fixture)
    devices.start()
    # The runner has no NeuTTS stack; this flow assumes it is installed.
    packages=patch("voxbridge.model_studio.missing_xtts_packages",return_value=[])
    packages.start()
    storage = tempfile.TemporaryDirectory()
    temporary = patch("voxbridge.studio.preferences",
                      side_effect=lambda root, configs, *args: preferences(Path(storage.name), configs, *args))
    temporary.start()
    server = Server()
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            desktop = browser.new_page(viewport={"width":1440,"height":920}, locale="es-ES")
            errors = []
            desktop.on("pageerror", lambda error: errors.append(str(error)))
            url = server.origin + "/#" + server.token
            desktop.goto(url)
            wait_for(desktop, "document.querySelector('#platform').textContent !== 'Local'")
            wait_for(desktop, "document.querySelector('#mic').options.length===3")
            assert desktop.locator("#live-badge").is_hidden()
            assert desktop.locator("#hero-title").is_visible()
            capture(desktop,"01-live")
            assert desktop.locator("#mic").input_value()=="alsa_input.test"
            assert desktop.locator("#mic-current").inner_text()=="Micrófono integrado"
            desktop.locator("#mic-trigger").click()
            assert desktop.locator("#mic-options").is_visible()
            capture(desktop,"02-devices")
            desktop.locator("#mic-options").get_by_role("option").nth(1).click()
            assert desktop.locator("#mic").input_value()=="bluez_input.00:11:22:33:44:55"
            assert desktop.locator("#mic-current").inner_text()=="Auriculares"
            desktop.locator("#mic-trigger").click()
            desktop.keyboard.press("Home")
            desktop.keyboard.press("Enter")
            assert desktop.locator("#mic").input_value()=="alsa_input.test"
            desktop.locator("#mic-trigger").click()
            desktop.locator("#mic-options").get_by_role("option").nth(1).click()
            assert "Silenciado" in desktop.locator("#mic-detail").inner_text()
            desktop.locator("#refresh").click()
            wait_for(desktop, "!document.querySelector('#refresh').disabled")
            assert desktop.locator("#mic").input_value()=="bluez_input.00:11:22:33:44:55"
            desktop.locator('.mode-card[data-mode="listen"]').click()
            assert not desktop.locator("#mic-controls").is_visible()
            assert desktop.locator("#listen-help").is_visible()
            assert desktop.locator('.mode-card[data-mode="listen"]').get_attribute("aria-pressed")=="true"
            desktop.locator('.mode-card[data-mode="call"]').click()
            assert desktop.locator("#mic-controls").is_visible()
            assert desktop.locator("#inMode").input_value() == "translate"
            desktop.locator("#inMode").select_option("captions")
            assert desktop.locator("#route-consent").is_visible()
            desktop.locator("#inMode").select_option("translate")
            assert not desktop.locator("#route-consent").is_visible()
            # Cancel, Escape and explicit consent use an in-app modal. Intercept
            # start requests to verify the consent payload without opening hardware.
            requested=[]
            def intercept_start(route):
                requested.append(route.request.post_data_json)
                route.fulfill(json=server.session.snapshot())
            desktop.route("**/api/start",intercept_start)
            desktop.locator("#start").click()
            dialog=desktop.locator("#consent-dialog")
            dialog.wait_for(state="visible")
            assert dialog.get_by_role("heading",name="Autorizar sesión de voz").is_visible()
            assert "installed.example" not in dialog.inner_text()
            capture(desktop,"03-consent")
            assert desktop.locator("#consent-accept").is_disabled()
            assert desktop.locator("#consent-cancel").evaluate("(e)=>document.activeElement===e")
            desktop.locator("#consent-cancel").click()
            dialog.wait_for(state="hidden")
            wait_for(desktop, "document.querySelector('#consent-requirements').children.length===0")
            assert not requested
            assert desktop.locator("#start").evaluate("(e)=>document.activeElement===e")
            desktop.locator("#start").click()
            dialog.wait_for(state="visible")
            desktop.keyboard.press("Escape")
            dialog.wait_for(state="hidden")
            wait_for(desktop, "document.querySelector('#consent-requirements').children.length===0")
            assert not requested
            desktop.locator("#start").click()
            dialog.wait_for(state="visible")
            desktop.locator("#consent-check-0").check()
            assert desktop.locator("#consent-accept").is_enabled()
            with desktop.expect_response("**/api/start"):
                desktop.locator("#consent-accept").click()
            dialog.wait_for(state="hidden")
            wait_for(desktop, "document.querySelector('#consent-requirements').children.length===0")
            assert len(requested)==1 and requested[0]["consent"] is True
            desktop.locator('.mode-card[data-mode="listen"]').click()
            desktop.locator("#start").click()
            dialog.wait_for(state="visible")
            assert dialog.get_by_role("heading",name="Autorizar contenido multimedia").is_visible()
            assert "sin micrófono" in desktop.locator("#consent-summary").inner_text()
            assert desktop.locator("#consent-summary").get_by_text("Micrófono",exact=True).count()==0
            desktop.locator("#consent-close").click()
            dialog.wait_for(state="hidden")
            wait_for(desktop, "document.querySelector('#consent-requirements').children.length===0")
            desktop.locator('.mode-card[data-mode="call"]').click()
            desktop.locator('[data-tab="settings"]').click()
            desktop.locator("#config").select_option("whisper-small.example")
            stages = desktop.locator("#current-profile dd:first-of-type").all_text_contents()
            assert "Whisper" in stages[0] and "OPUS-MT" in stages[1] and stages[2] == "PIPER"
            assert not desktop.locator(".settings-provider").evaluate("el => el.open")
            assert not desktop.locator(".diagnostics").evaluate("el => el.open")
            desktop.locator(".settings-provider summary").click()
            assert desktop.locator("#cloud-test").is_disabled()
            assert "Falta" not in desktop.locator("#provider-summary").inner_text()
            desktop.locator(".settings-provider summary").click()
            desktop.locator("button[data-density=comfortable]").click()
            assert desktop.locator("html").get_attribute("data-density") == "comfortable"
            desktop.locator("button[data-density=compact]").click()
            capture(desktop, "settings-local")
            desktop.locator("#settings-models").click()
            assert desktop.locator("#models").is_visible()
            desktop.locator('[data-tab="settings"]').click()
            desktop.locator("#config").select_option("cloud.example")
            assert desktop.locator("#current-profile .remote").count() == 2
            desktop.locator("#cloud").check()
            desktop.locator('[data-tab="live"]').click()
            desktop.locator("#start").click()
            dialog.wait_for(state="visible")
            assert desktop.locator("#consent-privacy-title").inner_text()=="Procesamiento híbrido"
            desktop.locator("#consent-check-0").check()
            assert desktop.locator("#consent-accept").is_disabled()
            desktop.locator("#consent-check-1").check()
            assert desktop.locator("#consent-accept").is_enabled()
            desktop.locator("#consent-cancel").click()
            dialog.wait_for(state="hidden")
            wait_for(desktop, "document.querySelector('#consent-requirements').children.length===0")
            assert len(requested)==1
            desktop.locator('[data-tab="settings"]').click()
            desktop.locator("#config").select_option("installed.example")
            desktop.locator("#cloud").uncheck()
            desktop.locator('[data-tab="live"]').click()
            desktop.unroute("**/api/start",intercept_start)
            # Inject session events into the server to exercise the real UI render path,
            # without claiming that browser automation has a physical microphone.
            prefix="voxbridge_"+"a"*32
            with server.session.lock:
                server.session.status="active"
                server.session.levels=[4096,0]
                server.session.call_routes={"microphone":prefix+"_microphone","speaker":prefix+"_call_audio"}
                server.session.append("caption",channel=0,original="Hola",translated="Hello")
                server.session.log("Models ready","success","engine","engine_ready")
                server.session.log("Test device warning","warning","runtime")
                server.session.append("metrics",channel=0,latency_ms=150,asr_ms=90,translation_ms=30)
            desktop.locator("#call-routes").wait_for(state="visible")
            assert desktop.locator("#call-route-mic").is_hidden()
            desktop.locator("#route-ids summary").click()
            # A status refresh must preserve the user's disclosure choice.
            with desktop.expect_response("**/api/status"):
                desktop.locator("#call-route-mic").wait_for(state="visible")
            assert desktop.locator("#call-route-mic").is_visible()
            assert desktop.locator("#call-route-mic").inner_text()==prefix+"_microphone"
            desktop.locator("#route-ids summary").click()
            assert desktop.locator("#mic-level").evaluate("(m)=>m.value")==4096
            assert desktop.locator("#transcript").get_by_text("Hello",exact=True).is_visible()
            desktop.locator("#export").click()
            dialog.wait_for(state="visible")
            assert dialog.get_by_role("heading",name="Guardar transcripción").is_visible()
            desktop.locator("#consent-cancel").click()
            dialog.wait_for(state="hidden")
            desktop.locator(".diagnostics summary").click()
            assert desktop.locator("#live-badge").is_visible()
            capture(desktop,"04-active")
            desktop.locator('.theme-switch [data-theme="light"]').click()
            for selector in ("#transcript .utterance p",".diag-message"):
                assert desktop.locator(selector).first.evaluate("""node=>{
                    const L = el => {
                      const rgb = el.match(/[0-9]+/g).slice(0,3).map(n=>Number(n)/255)
                        .map(v=>v<=0.04045?v/12.92:((v+0.055)/1.055)**2.4);
                      return rgb[0]*0.2126+rgb[1]*0.7152+rgb[2]*0.0722;
                    };
                    const parent=node.closest('.transcript-list,.diag-log-list');
                    return (L(getComputedStyle(parent).backgroundColor)+0.05)/(L(getComputedStyle(node).color)+0.05)>=4.5;
                }""")
            capture(desktop,"05-active-light")
            desktop.locator('.theme-switch [data-theme="dark"]').click()
            assert desktop.locator("#metric-latency").inner_text()=="150 ms"
            assert desktop.locator("#metric-tts").inner_text()=="—"
            assert desktop.locator("#logs").get_by_text("Modelos de IA inicializados").is_visible()
            desktop.locator("#log-filter").select_option("warning")
            assert desktop.locator("#logs").get_by_text("Test device warning").is_visible()
            assert not desktop.locator("#logs").get_by_text("Modelos de IA inicializados").is_visible()
            desktop.locator("#log-search").fill("not present")
            assert desktop.locator("#logs").get_by_text("Ningún evento coincide con el filtro.").is_visible()
            desktop.locator("#log-search").fill("")
            desktop.locator("#log-filter").select_option("all")
            desktop.locator("#log-clear").click()
            wait_for(desktop, "document.querySelector('#log-clear').disabled")
            assert desktop.locator("#transcript").get_by_text("Hello",exact=True).is_visible()
            with server.session.lock:
                server.session.status="idle"
                server.session.events.clear()
            desktop.locator("#mine").wait_for(state="visible")
            wait_for(desktop, "!document.querySelector('#mine').disabled")
            desktop.locator("#mine").select_option("en")
            assert desktop.locator("#outMode").input_value() == "normalize"
            desktop.locator('[data-tab="files"]').click()
            assert desktop.locator("#file-source").input_value() == "es"
            assert desktop.locator("#file-run").is_disabled()
            clip = io.BytesIO()
            with wave.open(clip, "wb") as stream:
                stream.setparams((1, 2, 16000, 0, "NONE", "NONE"))
                stream.writeframes(bytes(32000))
            desktop.locator("#file-input").set_input_files(
                {"name":"demo.wav", "mimeType":"audio/wav", "buffer":clip.getvalue()})
            wait_for(desktop, "document.querySelector('#file-preview').duration === 1")
            desktop.locator('[data-file-stage="voice"]').click()
            assert desktop.locator("#model-use").input_value() == "file"
            desktop.locator("#file-return").click()
            capture(desktop, "files-ready")
            desktop.route("**/api/translate-file", lambda route: route.fulfill(
                status=200, content_type="audio/wav", body=clip.getvalue()))
            desktop.locator("#file-run").click()
            desktop.locator("#file-download").wait_for(state="visible")
            assert desktop.locator("#file-download").get_attribute("download") == "demo-en.wav"
            wait_for(desktop, "document.querySelector('#file-result').duration === 1")
            desktop.locator("#file-target").select_option("es")
            assert desktop.locator("#file-download").is_hidden()
            assert desktop.locator("#mine").input_value() == "en"
            desktop.locator("#file-clear").click()
            assert desktop.locator("#file-run").is_disabled()
            assert desktop.locator("#platform svg").count() == 1
            assert desktop.locator("#platform").get_attribute("aria-label")
            desktop.route("**/api/hex-status", lambda route: route.fulfill(json={"cli": True}))
            desktop.route("**/api/hex-models", lambda route: route.fulfill(
                json={"models":[{"name":"Local EN","installed":True}]}))
            desktop.locator('[data-tab="hex"]').click()
            desktop.get_by_text("Comando de Hex disponible").wait_for()
            assert desktop.locator("#hex-run").is_disabled()
            desktop.locator("#hex-input").fill("meeting.wav")
            assert desktop.locator("#hex-run").is_enabled()
            desktop.locator("#hex-check").click()
            desktop.locator("#hex-live-catalog").get_by_text("Local EN", exact=False).wait_for()
            capture(desktop,"hex-connected")
            desktop.locator("#hex-use").select_option("listen")
            desktop.locator("#hex-models").click()
            assert desktop.locator("#model-use").input_value()=="listen"
            assert desktop.locator("#config").input_value()=="installed.example"
            desktop.locator('[data-tab="practice"]').click()
            assert desktop.locator(".path-picker").count() == 7
            with patch("voxbridge.studio.pick_path", side_effect=["/tmp/Mi modelo", "/tmp/Frase 1.wav", None]):
                for field, selected in [("phone-model", "/tmp/Mi modelo"), ("phone-reference", "/tmp/Frase 1.wav")]:
                    desktop.locator("#"+field+"-browse").click()
                    wait_for(desktop, "(args) => document.getElementById(args[0]).value===args[1]", arg=[field,selected])
                desktop.locator("#phone-reference-browse").click()
                wait_for(desktop, "!document.getElementById('phone-reference-browse').disabled")
                assert desktop.locator("#phone-reference").input_value() == "/tmp/Frase 1.wav"
            check_practice_layout(desktop, stacked=False)
            desktop.set_viewport_size({"width":942,"height":847})
            check_practice_layout(desktop, stacked=False)
            capture(desktop,"practice-942")
            desktop.set_viewport_size({"width":1440,"height":920})
            assert not desktop.locator('#practice-config option[value="glossary.example"]').count()
            desktop.locator("#practice-language").select_option("es")
            assert not desktop.locator('#practice-config option[value="flite-en"]').count()
            desktop.locator("#practice-language").select_option("en")
            desktop.locator("#practice-config").select_option("flite-en")
            desktop.locator("#practice-text").fill("I have no blockers today.")
            desktop.locator("#practice-run").click()
            desktop.locator("#practice-audio").wait_for(state="visible", timeout=30000)
            wait_for(desktop, "document.querySelector('#practice-audio').readyState >= 2")
            assert desktop.locator("#practice-audio").evaluate("(a)=>a.duration") > 0.5
            desktop.locator('[data-tab="settings"]').click()
            assert desktop.locator("#settings").is_visible()
            desktop.locator('[data-tab="live"]').click()
            assert desktop.evaluate("document.documentElement.scrollWidth <= innerWidth")
            mobile = browser.new_page(viewport={"width":390,"height":844}, is_mobile=True, has_touch=True, locale="es-ES")
            mobile.goto(url)
            wait_for(mobile, "document.querySelector('#platform').textContent !== 'Local'")
            assert mobile.evaluate("document.documentElement.scrollWidth <= innerWidth")
            # Compact mobile header: 7 tab cells in 3 columns still keep the
            # sidebar short (was <160 with six tabs, before the history tab).
            assert mobile.locator(".sidebar").bounding_box()["height"] < 200
            assert mobile.locator("#start").bounding_box()["y"] < mobile.locator(".transcript").bounding_box()["y"]
            capture(mobile,"06-narrow")
            for tab in ("settings", "files", "hex", "practice", "live"):
                mobile.locator(f'[data-tab="{tab}"]').click()
                if tab == "settings":
                    profile = mobile.locator(".settings-profile").bounding_box()
                    assert mobile.locator(".settings-privacy").bounding_box()["y"] > profile["y"] + profile["height"]
                    capture(mobile, "settings-390")
                if tab == "files":
                    source, target = [card.bounding_box() for card in mobile.locator(".file-card").all()]
                    assert target["y"] >= source["y"] + source["height"] + 11
                    capture(mobile, "files-narrow")
                if tab == "practice":
                    check_practice_layout(mobile, stacked=True)
                    capture(mobile,"practice-390")
                assert mobile.evaluate("document.documentElement.scrollWidth <= innerWidth")
            mobile.locator('[data-tab="models"]').click()
            capture(mobile,"07-narrow-models")
            assert mobile.evaluate("document.documentElement.scrollWidth <= innerWidth")
            desktop.set_viewport_size({"width":1366,"height":768})
            assert desktop.locator("#start").bounding_box()["y"] < 730
            desktop.locator('[data-tab="models"]').click()
            desktop.locator("#model-use").select_option("listen")
            desktop.locator("[data-preset=quality]").click()
            desktop.locator('[data-profile="hex.example"]').click()
            desktop.locator("[data-stage=translation]").click()
            desktop.locator('[data-profile="cloud.example"]').click()
            assert desktop.locator("#model-privacy").inner_text()=="Híbrido"
            desktop.locator("[data-stage=voice]").click()
            assert desktop.locator("#model-cards button[aria-pressed=true]").count()==1
            assert desktop.locator('[data-operation="benchmark"]').is_disabled()
            assert desktop.locator("#library").is_visible()
            assert desktop.locator(".model-catalog").bounding_box()["x"] < desktop.locator(".model-profile").bounding_box()["x"]
            assert desktop.locator("#bundle-items > div").count()==8
            desktop.locator('.theme-switch [data-theme="light"]').click()
            wait_for(desktop, "document.querySelector('#model-save').textContent.includes('guardadas') && document.documentElement.dataset.theme==='light'")
            desktop.evaluate("() => saving")
            desktop.reload()
            wait_for(desktop, "document.documentElement.dataset.theme==='light'")
            assert desktop.locator("#config").input_value()=="installed.example"
            desktop.locator("[data-mode=listen]").click()
            assert desktop.locator("#config").input_value()=="hex.example"
            desktop.locator('[data-tab="models"]').click()
            assert desktop.locator("[data-preset=quality]").get_attribute("aria-pressed")=="true"
            assert desktop.locator("#model-privacy").inner_text()=="Híbrido"
            assert "Hex" in desktop.locator("#model-chain").inner_text()
            desktop.locator("[data-stage=translation]").click()
            assert desktop.locator("#model-cards button[aria-pressed=true]").get_attribute("data-profile")=="cloud.example"
            capture(desktop,"08-models-light")
            desktop.locator('[data-stage="clone"]').click()
            desktop.locator('[data-profile="voice-clone.example"]').click()
            desktop.locator('[data-tab="live"]').click()
            assert "NeuTTS" in desktop.locator("#live-check").inner_text()
            desktop.locator("#live-check button").click()
            assert desktop.locator('[data-stage="voice"]').get_attribute("aria-pressed") == "true"
            assert desktop.locator("#model-use").input_value() == "listen"
            desktop.locator('[data-profile="installed.example"]').click()
            assert "NeuTTS" not in desktop.locator("#live-check").text_content()
            assert not errors, errors
            browser.close()
    finally:
        temporary.stop()
        storage.cleanup()
        devices.stop()
        packages.stop()
        server.shutdown()
        server.server_close()
        worker.join()
    print("Studio browser smoke passed")


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--screenshots",type=Path)
    main(parser.parse_args().screenshots)
