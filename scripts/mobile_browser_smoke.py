"""Actual two-browser WebRTC smoke. Synthetic microphone; local fake ASR/translation and real Flite."""
import asyncio
from pathlib import Path
import sys
from unittest.mock import Mock
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from aiohttp import web
from playwright.async_api import async_playwright
from voxbridge.signaling import Signaling
from voxbridge.mobile_inference import MobileInference
from voxbridge.providers import Providers,Flite

async def main():
    asr=Mock();asr.transcribe.return_value="Hello"
    translator=Mock();translator.translate.return_value="Hello"
    inference=MobileInference(providers=Providers(asr,translator,Flite()))
    service=Signaling("a"*32,inference=inference)
    runner=web.AppRunner(service.app());await runner.setup()
    site=web.TCPSite(runner,"127.0.0.1",0);await site.start()
    host="http://127.0.0.1:"+str(site._server.sockets[0].getsockname()[1])
    try:
        async with async_playwright() as p:
            browser=await p.chromium.launch(args=["--use-fake-ui-for-media-stream","--use-fake-device-for-media-stream","--autoplay-policy=no-user-gesture-required"])
            context=await browser.new_context(permissions=["microphone"])
            response=await context.request.post(host+"/rooms",headers={"Authorization":"Bearer "+"a"*32})
            room=await response.json()
            a=await context.new_page();b=await context.new_page()
            for page,role,lang,other in ((a,"caller","en","en"),(b,"callee","en","en")):
                await page.goto(host+"/mobile/")
                await page.locator("#room").fill(room["room"])
                await page.locator("#role").select_option(role)
                await page.locator("#token").fill(room["credentials"][role])
                await page.locator("#mine").select_option(lang)
                await page.locator("#theirs").select_option(other)
                await page.locator("#consent").check();await page.locator("#processing").check()
            # Outgoing caller goes through the generated-only MediaStreamDestination.
            await a.locator("#out").select_option("normalize")
            await b.locator("#in").select_option("captions")
            await a.locator("#join").click();await b.locator("#join").click()
            await a.get_by_text("En llamada",exact=True).wait_for(timeout=20000)
            await b.get_by_text("En llamada",exact=True).wait_for(timeout=20000)
            await a.locator("#captions .utterance").first.wait_for(timeout=30000)
            await b.locator("#captions .utterance").first.wait_for(timeout=30000)
            await a.locator("#end").click()
            await b.get_by_text("Sin conexión",exact=True).wait_for(timeout=10000)
            await browser.close()
    finally:await runner.cleanup()
    print("Two-browser WebRTC and private processed PCM smoke passed")
if __name__=="__main__":asyncio.run(main())
