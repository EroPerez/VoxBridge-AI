"""Actual two-browser WebRTC smoke. Synthetic microphone; local fake ASR/translation and real Flite."""
import array
import asyncio
import argparse
import math
import tempfile
import wave
from pathlib import Path
import sys
from unittest.mock import Mock, AsyncMock
import os
from contextlib import suppress
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from aiohttp import web
from playwright.async_api import async_playwright
from voxbridge.signaling import Signaling
from voxbridge.meeting_mic import MeetingMic
from voxbridge.mobile_inference import MobileInference
from voxbridge.providers import Providers,Flite

def speech_like_wav(path):
    """Looping fake microphone: Chromium's built-in beep is too short to count as a phrase."""
    burst=array.array("h",(int(9000*math.sin(2*math.pi*440*i/48000)*(.6+.4*math.sin(2*math.pi*5*i/48000))) for i in range(36000)))
    with wave.open(str(path),"wb") as audio:
        audio.setnchannels(1);audio.setsampwidth(2);audio.setframerate(48000)
        audio.writeframes(burst.tobytes()+bytes(72000*2))

async def check_microphone(context, host, mic, screenshots):
    response = await context.request.post(host+"/meeting-mics", headers={"Authorization":"Bearer "+"a"*32})
    assert response.status == 201
    ticket = await response.json()
    page = await context.new_page()
    await page.goto(host + "/mobile/listen.html#meeting")
    await page.select_option("#output", "meeting")
    for platform in ("Microsoft Teams", "Zoom", "Google Meet"):
        await page.select_option("#platform", label=platform)
        assert platform in await page.inner_text("#steps")
    for width in (320,430,390):
        await page.set_viewport_size({"width":width,"height":844})
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if screenshots:
        await page.screenshot(path=str(screenshots/"meeting-mic.png"), full_page=True)
    await page.fill("#key",ticket["room"]+"."+ticket["credentials"]["mic"])
    await page.click("#start")
    assert "permiso" in await page.inner_text("#notice")
    await page.check("#consent")
    recorder = None
    if isinstance(mic, MeetingMic):
        recorder = await asyncio.create_subprocess_exec(
            "parec", "--server="+mic.pulse.server, "--device="+mic.name, "--raw",
            "--format=s16le","--rate=16000","--channels=1","--latency-msec=40",
            stdout=asyncio.subprocess.PIPE)
    try:
        await page.click("#start")
        await page.wait_for_selector("#lines strong",timeout=18000)
        assert "blockers" in await page.locator("#lines strong").first.inner_text()
        if recorder:
            async def audible():
                while True:
                    data = await recorder.stdout.read(8192)
                    assert data, "Meeting input vanished"
                    if any(data):
                        return
            await asyncio.wait_for(audible(), 6)
        else:
            assert mic.play.await_count >= 1 and any(mic.play.await_args.args[0])
        await page.click("#stop")
        assert not await page.is_checked("#consent")
    finally:
        if recorder:
            with suppress(ProcessLookupError):
                recorder.terminate()
            await recorder.communicate()
        await page.close()


async def main(screenshots=None):
    if screenshots: screenshots.mkdir(parents=True,exist_ok=True)
    asr=Mock();asr.transcribe.return_value="Hello"
    translator=Mock();translator.translate.return_value="Hello"
    inference=MobileInference(providers=Providers(asr,translator,Flite()))
    mic = MeetingMic() if os.environ.get("VOX_TEST_ISOLATED_PULSE") == "1" else Mock(play=AsyncMock())
    service=Signaling("a"*32,inference=inference,meeting_mic=mic)
    runner=web.AppRunner(service.app());await runner.setup()
    site=web.TCPSite(runner,"127.0.0.1",0);await site.start()
    host="http://127.0.0.1:"+str(site._server.sockets[0].getsockname()[1])
    try:
        with tempfile.TemporaryDirectory() as temp:
         microphone=Path(temp)/"microphone.wav";speech_like_wav(microphone)
         async with async_playwright() as p:
            browser=await p.chromium.launch(args=["--allow-loopback-in-peer-connection","--use-fake-ui-for-media-stream","--use-fake-device-for-media-stream",f"--use-file-for-fake-audio-capture={microphone}","--autoplay-policy=no-user-gesture-required"])
            context=await browser.new_context(permissions=["microphone"], viewport={"width":390,"height":844}, is_mobile=True, has_touch=True)
            asr.transcribe.return_value="Hola, ¿hay algún bloqueo?"
            translator.translate.return_value="Hi, are there any blockers?"
            await check_microphone(context, host, mic, screenshots)
            listener = await context.new_page()
            await listener.goto(host + "/mobile/listen.html#meeting")
            for width in (320,430,390):
                await listener.set_viewport_size({"width":width,"height":844})
                assert await listener.evaluate("document.documentElement.scrollWidth <= innerWidth")
            if screenshots:
                await listener.screenshot(path=str(screenshots/"meeting.png"),full_page=True)
                await listener.goto(host + "/mobile/listen.html")
                await listener.screenshot(path=str(screenshots/"listen.png"),full_page=True)
            response = await context.request.post(host+"/listeners",headers={"Authorization":"Bearer "+"a"*32})
            ticket = await response.json()
            await listener.fill("#key",ticket["room"]+"."+ticket["credentials"]["listener"])
            await listener.click("#start")
            assert "permiso" in await listener.inner_text("#notice")
            await listener.check("#consent")
            await listener.fill("#key",ticket["room"]+"."+"x"*43)
            await listener.click("#start")
            await listener.get_by_text("Pase inválido o caducado.",exact=False).wait_for(timeout=5000)
            await listener.fill("#key",ticket["room"]+"."+ticket["credentials"]["listener"])
            await listener.check("#consent")
            await listener.select_option("#direction","es")
            await listener.check("#voice")
            await listener.click("#start")
            await listener.wait_for_selector("#lines strong",timeout=18000)
            assert await listener.locator("#lines strong").first.inner_text()=="Hi, are there any blockers?"
            if screenshots: await listener.screenshot(path=str(screenshots/"active.png"),full_page=True)
            await listener.click("#stop")
            assert not await listener.is_checked("#consent")
            await listener.click("#clear")
            assert not await listener.locator("#lines article").count()
            await listener.close()
            asr.transcribe.return_value=translator.translate.return_value="Hello"
            response=await context.request.post(host+"/rooms",headers={"Authorization":"Bearer "+"a"*32})
            room=await response.json()
            # A separate page captures setup without room credentials.
            if screenshots:
                preview=await context.new_page()
                await preview.goto(host+"/mobile/call.html")
                await preview.locator("#out").select_option("translate")
                await preview.locator("#in").select_option("captions")
                for width in (320,390,430):
                    await preview.set_viewport_size({"width":width,"height":844})
                    await preview.screenshot(path=str(screenshots/f"setup-{width}.png"),full_page=True)
                await preview.close()
            a=await context.new_page();b=await context.new_page()
            for page,role,lang,other in ((a,"caller","en","en"),(b,"callee","en","en")):
                await page.goto(host+"/mobile/call.html")
                assert await page.locator("#hero").is_visible()
                assert await page.locator("#session").is_hidden()
                for width in (320,390,430):
                    await page.set_viewport_size({"width":width,"height":844})
                    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"Setup overflow at {width}px"
                await page.set_viewport_size({"width":390,"height":844})
                old=await page.locator("#mine").input_value()
                other_old=await page.locator("#theirs").input_value()
                await page.locator("#swap").click()
                assert await page.locator("#mine").input_value()==other_old
                assert await page.locator("#theirs").input_value()==old
                assert await page.locator("#mine-flag").get_attribute("data-language")==other_old
                assert await page.locator("#theirs-flag").get_attribute("data-language")==old
                await page.locator("#join").click()
                assert "Autoriza" in await page.locator("#error").inner_text()
                assert await page.locator("#consent").get_attribute("aria-invalid")=="true"
                await page.locator("#consent").check()
                await page.locator("#join").click()
                assert await page.locator("#room").get_attribute("aria-invalid")=="true"
                await page.locator("#room").fill(room["room"])
                await page.locator("#join").click()
                assert await page.locator("#token").get_attribute("aria-invalid")=="true"
                await page.locator("#role").select_option(role)
                await page.locator("#token").fill(room["credentials"][role])
                await page.locator("#reveal-token").click()
                assert await page.locator("#token").get_attribute("type")=="text"
                await page.locator("#reveal-token").click()
                assert await page.locator("#token").get_attribute("type")=="password"
                await page.locator("#mine").select_option(lang)
                await page.locator("#theirs").select_option(other)
                await page.locator("#consent").check();await page.locator("#processing").check()
            # Outgoing caller goes through the generated-only MediaStreamDestination.
            await a.locator("#out").select_option("normalize")
            await a.locator("#in").select_option("captions")
            await b.locator("#in").select_option("captions")
            assert await a.locator("#out-value").inner_text()=="Pronunciación estándar"
            assert await b.locator("#in-value").inner_text()=="Transcripción traducida"
            await a.locator("#join").click();await b.locator("#join").click()
            await a.get_by_text("En llamada",exact=True).wait_for(timeout=20000)
            await b.get_by_text("En llamada",exact=True).wait_for(timeout=20000)
            for page in (a,b):
                assert await page.locator("#hero").is_hidden()
                assert await page.locator("#session").is_visible()
                assert await page.locator("#engine-status").is_visible()
                assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            await a.locator("#captions .utterance").first.wait_for(timeout=30000)
            await b.locator("#captions .utterance").first.wait_for(timeout=30000)
            if screenshots:
                for width in (320,390,430):
                    await a.set_viewport_size({"width":width,"height":844})
                    assert await a.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    await a.screenshot(path=str(screenshots/f"call-{width}.png"),full_page=True)
                await a.set_viewport_size({"width":390,"height":844})
            await a.locator("#mute").click()
            assert await a.locator("#mute").get_attribute("aria-pressed")=="true"
            assert await a.locator("#mute").get_attribute("aria-label")=="Activar mi micrófono"
            assert await a.locator("#mute").inner_text()==""
            assert "silenciado" in await a.locator("#mute-label").inner_text()
            sent=await a.locator('.utterance[data-channel="out"]').count()
            received=await a.locator('.utterance[data-channel="in"]').count()
            await a.locator('.utterance[data-channel="in"]').nth(received).wait_for(timeout=30000)
            assert await a.locator('.utterance[data-channel="out"]').count()==sent
            if screenshots:
                await a.screenshot(path=str(screenshots/"call-muted.png"),full_page=True)
            await a.locator("#mute").click()
            assert await a.locator("#mute").get_attribute("aria-pressed")=="false"
            await a.locator('.utterance[data-channel="out"]').nth(sent).wait_for(timeout=30000)
            await a.locator("#end").click()
            await b.get_by_text("Sin conexión",exact=True).wait_for(timeout=10000)
            assert await b.locator("#hero").is_visible()
            assert await b.locator("#session").is_hidden()
            await browser.close()
    finally:await runner.cleanup()
    print("Two-browser WebRTC and private processed PCM smoke passed")
if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots",type=Path,help="Capture setup and synthetic-call UI at three mobile widths")
    asyncio.run(main(parser.parse_args().screenshots))
