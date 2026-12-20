"""Exercise personal listening with the installed local models and a synthetic microphone."""

import argparse
import asyncio
import secrets
import wave
import tempfile
import sys
from pathlib import Path
from aiohttp import web
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from voxbridge.providers import load_providers
from voxbridge.mobile_inference import MobileInference
from voxbridge.signaling import Signaling


async def run(args):
    config = args.config
    admin = secrets.token_urlsafe(48)
    tts = load_providers(config, needs=("tts",)).tts
    inference = MobileInference(config)
    service = Signaling(admin, inference=inference)
    runner = web.AppRunner(service.app())
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    host = "http://127.0.0.1:" + str(site._server.sockets[0].getsockname()[1])
    try:
        with tempfile.TemporaryDirectory() as tmp:
            token = Path(tmp) / "key"
            token.write_text(admin)
            token.chmod(0o600)
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                str(ROOT / "scripts/create_mobile_room.py"),
                "--listener",
                "--server",
                host,
                "--output-dir",
                tmp + "/inv",
                "--admin-token-file",
                str(token),
            )
            assert await proc.wait() == 0
            key = (Path(tmp) / "inv/listener.txt").read_text().strip()
            for lang, text, word in [
                ("en", "Good morning. The meeting starts at nine.", "reuni"),
                ("es", "Buenos días. La reunión empieza a las nueve.", "meeting"),
            ]:
                mic = Path(tmp) / "test.wav"
                with wave.open(str(mic), "wb") as audio:
                    audio.setnchannels(1)
                    audio.setsampwidth(2)
                    audio.setframerate(16000)
                    audio.writeframes(
                        bytes(16000) + tts.speak(text, lang) + bytes(320000)
                    )
                async with async_playwright() as pw:
                    browser = await pw.chromium.launch(
                        executable_path=args.chromium,
                        args=[
                            "--use-fake-ui-for-media-stream",
                            "--use-fake-device-for-media-stream",
                            f"--use-file-for-fake-audio-capture={mic}",
                            "--autoplay-policy=no-user-gesture-required",
                        ],
                    )
                    page = await browser.new_page(
                        viewport={"width": 390, "height": 844},
                        permissions=["microphone"],
                    )
                    await page.goto(host + "/mobile/listen.html#meeting")
                    await page.fill("#key", key)
                    await page.select_option("#direction", lang)
                    await page.check("#voice")
                    await page.check("#consent")
                    await page.click("#start")
                    await page.locator(
                        "#lines strong, #notice:not(:empty)"
                    ).first.wait_for(timeout=40000)
                    print(
                        await page.inner_text("#notice"),
                        await page.inner_text("#lines"),
                        flush=True,
                    )
                    if args.screenshots:
                        args.screenshots.mkdir(parents=True, exist_ok=True)
                        await page.screenshot(
                            path=str(args.screenshots / f"real-{lang}.png")
                        )
                    assert word in (await page.inner_text("#lines strong")).lower()
                    await page.click("#stop")
                    await browser.close()
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config", default=str(ROOT / "configs/installed.example.json")
    )
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", type=Path)
    asyncio.run(run(parser.parse_args()))
