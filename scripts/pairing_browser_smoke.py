"""Studio and mobile integration over HTTPS. No audio capture or real models needed."""
import asyncio
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import Mock, patch

from aiohttp import web
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from voxbridge import studio
from voxbridge.signaling import Signaling


def main():
    with tempfile.TemporaryDirectory() as tmp, patch.multiple(
        studio, ROOT=Path(tmp), CONFIGS={}, list_devices=lambda: dict(sinks=[], sources=[])
    ), sync_playwright() as pw:
        import ssl
        cert, key, _ = studio.local_certificates("127.0.0.1")
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert, key)
        server = studio.Server()
        server.signaling_admin = "a"*32
        server.signaling_child = Mock()
        server.signaling_child.poll.return_value = None
        server.mobile_profile = "Local · Piper"
        server.shared_session = ""
        server.session.status = "active"
        server.session.mobile_id = "first"
        server.session.mobile_route = dict(enabled=True,mine="es",theirs="en",listen=False)
        server.session.operation = "start"
        server.session.append("caption", channel=1, original="old", translated="anterior")
        loop = asyncio.new_event_loop()
        runner = web.AppRunner(Signaling(server.signaling_admin, inference=Mock()).app())
        async def start():
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=tls)
            await site.start()
            return runner.addresses[0][1]
        threading.Thread(target=loop.run_forever, daemon=True).start()
        port = asyncio.run_coroutine_threadsafe(start(), loop).result(10)
        origin = f"https://127.0.0.1:{port}"
        server.signaling_meta = dict(bind="127.0.0.1", port=port, mobileAccess=True, ready=True,
                                     origin=origin, caUrl=origin+"/ca.crt", url=origin+"/mobile/")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            browser = pw.chromium.launch()
            context = browser.new_context(ignore_https_errors=True, locale="es-ES")
            pc = context.new_page()
            phone = context.new_page()
            phone.set_viewport_size({"width":390, "height":844})
            for page in [pc, phone]:
                page.set_default_timeout(7000)
                page.on("pageerror", lambda error: print(error))
            pc.goto(server.origin + "/#" + server.token)
            pc.click("[data-tab=settings]")
            pc.click("#signaling-details summary")
            assert pc.inner_text("#pair-origin") == origin
            pc.click("#pair-trust summary")
            assert pc.is_visible("#signaling-ca-copy")
            assert server.create_room()["room"]
            invites = []
            pc.on("request", lambda r: invites.append(r.url) if r.url.endswith("/api/pair")
                  and r.post_data_json.get("op") == "invite" else None)
            pc.evaluate("""() => {
                const button = document.getElementById("pair-create");
                button.click();
                if (!button.disabled) throw Error("Invitation not locked");
                button.click();
            }""")
            pc.wait_for_selector("#pair-qr")
            assert len(invites) == 1 and pc.is_enabled("#pair-create")
            assert pc.eval_on_selector("#pair-qr", "img=>img.naturalWidth > 100")
            invitation = pc.evaluate("pairUrl")
            phone.goto(origin + "/mobile/listen.html#pair")
            phone.fill("#pc-link", invitation)
            phone.click("#pc-join")
            phone.wait_for_selector("#pc-code")
            assert "#" not in phone.url
            pc.wait_for_selector(".paired-device")
            assert phone.inner_text("#pc-code") in pc.inner_text(".paired-device")
            for box in pc.locator(".paired-device input").all():
                box.check()
            pc.click(".paired-device button:first-child")
            phone.wait_for_selector("#pc-listener")
            phone.emulate_media(color_scheme="light")
            assert phone.eval_on_selector("#pc-select", "s=>getComputedStyle(s).color") == "rgb(67, 86, 117)"
            phone.emulate_media(color_scheme="dark")
            with server.session.lock:
                server.session.append("partial", channel=1, text="Can we review")
            phone.wait_for_selector("#pc-lines .pc-speaker")
            assert "En curso" in phone.inner_text("#pc-lines")
            with server.session.lock:
                server.session.append("caption", channel=1, original="The build passed on both platforms.",
                                      translated="La compilación pasó en ambas plataformas.")
                server.session.append("caption", channel=1, original="Can we review the pull request before the meeting?",
                                      translated="¿Podemos revisar el PR antes de la reunión?")
            phone.wait_for_selector("#pc-lines strong")
            lines = phone.inner_text("#pc-lines")
            assert "Interlocutor" in lines and "reunión" in lines and "En curso" not in lines and "anterior" not in lines
            assert phone.inner_text("#pc-lang") == "EN → ES"
            for width in (320,390,430):
                phone.set_viewport_size({"width":width,"height":844})
                assert phone.evaluate("document.documentElement.scrollWidth <= innerWidth")
            phone.set_viewport_size({"width":390,"height":844})
            assert phone.evaluate("document.documentElement.scrollWidth <= innerWidth")
            phone.click("#pc-listener")
            phone.wait_for_selector("#setup")
            assert len(phone.input_value("#key")) == 76
            assert not phone.is_checked("#consent")
            phone.click("#pc-back")
            assert not phone.input_value("#key")
            def accept_stop():
                server.session.status = "stopping"

            with patch.object(server.session, "stop", side_effect=accept_stop) as stop:
                phone.click("#pc-stop")
                phone.click("#pc-yes")
                pc.wait_for_timeout(2400)
                stop.assert_called_once()
            # The linked device card has two secondary buttons: "Renovar acceso"
            # (btn-ico) and "Revocar acceso". Target the revoke one explicitly.
            pc.click(".paired-device .secondary:not(.btn-ico)")
            phone.wait_for_selector("#pc-form")
            assert not phone.input_value("#key")
            assert not phone.text_content("#pc-lines")
            pc.click("#pair-create")
            pc.wait_for_selector("#pair-qr")
            phone.goto(pc.evaluate("pairUrl"))
            phone.wait_for_selector("#pc-code")
            assert "#" not in phone.url
            phone.route("**/pair/leave", lambda route: route.abort(), times=1)
            phone.click("#pc-leave")
            phone.get_by_text("Reintentar desvinculación").wait_for()
            assert not phone.is_visible("#pc-form")
            phone.click("#pc-leave")
            phone.wait_for_selector("#pc-form")
            assert "Acceso retirado" in phone.inner_text("#pc-status")
            browser.close()
            print("Studio and mobile pairing smoke passed")
        finally:
            server.shutdown()
            server.server_close()
            asyncio.run_coroutine_threadsafe(runner.cleanup(), loop).result(10)
            loop.call_soon_threadsafe(loop.stop)


if __name__ == "__main__":
    main()
