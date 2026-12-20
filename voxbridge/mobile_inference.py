"""Optional personal-host inference for mobile calls. No cloud or audio persistence."""
import asyncio
import base64
import binascii
from concurrent.futures import ThreadPoolExecutor
import multiprocessing as mp
import queue
from .pipeline import Route, process, MAX_SEGMENT_FRAMES, FRAME
from .providers import load_config, load_providers

MAX_PCM = MAX_SEGMENT_FRAMES * FRAME
MAX_REQUEST = 4 * ((MAX_PCM + 2) // 3) + 4096


def parse_phrase(data):
    if not isinstance(data, dict) or set(data) != {"source", "target", "mode", "pcm"}:
        raise ValueError("Invalid phrase")
    route = Route(data["source"], data["target"], data["mode"])
    if route.mode not in ("captions", "translate", "normalize"):
        raise ValueError("Invalid inference mode")
    raw = data["pcm"]
    if not isinstance(raw, str) or len(raw) > MAX_REQUEST:
        raise ValueError("Invalid audio")
    try:
        pcm = base64.b64decode(raw, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("Invalid audio encoding") from None
    if not 8 * FRAME <= len(pcm) <= MAX_PCM or len(pcm) % FRAME:
        raise ValueError("Audio must be bounded 16 kHz PCM in 20 ms frames")
    return route, pcm


def infer_result(providers, route, pcm):
    metrics = {}
    original, translated, audio = process(providers, pcm, route, metrics)
    return {"original": original[:4000], "translated": translated[:4000],
            "pcm": base64.b64encode(audio).decode("ascii"), "metrics": metrics}


def model_worker(config, requests, results):
    try:
        providers = load_providers(config, False)
        results.put(("ready",), timeout=2)
        while True:
            job = requests.get()
            if job is None:
                return
            route, pcm = job
            results.put(("result", infer_result(providers, route, pcm)), timeout=2)
    except BaseException:
        try: results.put(("error",), timeout=1)
        except queue.Full: pass


class MobileInference:
    def __init__(self, config=None, *, providers=None, deadline=20):
        self.providers = providers  # explicit injection for isolated contract tests
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vox-mobile")
        self.deadline = deadline
        self.active = 0
        self.failed = False
        self.worker = self.requests = self.results = None
        if providers is None:
            cfg, _ = load_config(config)
            if cfg.get("profile", "local") != "local":
                raise ValueError("Mobile private-host inference must use a local profile")
            ctx = mp.get_context("spawn")
            self.requests = ctx.Queue(1)
            self.results = ctx.Queue(1)
            self.worker = ctx.Process(target=model_worker, args=(str(config), self.requests,self.results),daemon=True)
            self.worker.start()
            try:
                reply = self.results.get(timeout=120)
                if reply != ("ready",):raise RuntimeError("Private inference model initialization failed")
            except BaseException:
                self.close()
                raise

    def _infer(self, route, pcm):
        if self.failed:raise RuntimeError("Private inference unavailable")
        if self.providers is not None:
            return infer_result(self.providers,route,pcm)
        self.requests.put((route,pcm), timeout=1)
        reply = self.results.get(timeout=self.deadline)
        if reply[0] != "result":
            raise RuntimeError("Private inference worker failed")
        return reply[1]

    def _stop_worker(self):
        if self.worker is not None and self.worker.is_alive():
            self.worker.terminate()
            self.worker.join(2)
            if self.worker.is_alive():self.worker.kill();self.worker.join(2)

    async def run(self, route, pcm):
        if self.failed or self.active >= 2:
            raise RuntimeError("Private inference busy or unavailable")
        self.active += 1
        future = None
        try:
            loop = asyncio.get_running_loop()
            future = loop.run_in_executor(self.executor, self._infer, route, pcm)
            return await asyncio.wait_for(asyncio.shield(future), self.deadline)
        except (Exception, asyncio.CancelledError):
            self.failed = True
            if future is not None:
                future.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)
            await asyncio.to_thread(self._stop_worker)
            raise
        finally:
            self.active -= 1

    def close(self):
        if not self.failed and self.worker is not None and self.worker.is_alive() and not self.active:
            # Give an idle model process time to release native inference resources.
            try:
                self.requests.put_nowait(None)
                self.worker.join(3)
            except queue.Full:
                pass
        self.failed = True
        self._stop_worker()
        self.executor.shutdown(wait=False, cancel_futures=True)
        for channel in (self.requests,self.results):
            if channel is not None:
                channel.cancel_join_thread();channel.close()
