"""Optional personal-host inference for mobile calls. No cloud or audio persistence."""
import asyncio
import base64
import binascii
from concurrent.futures import ThreadPoolExecutor
import multiprocessing as mp
import queue
import threading
import time
from .pipeline import Route, process, MAX_SEGMENT_FRAMES, FRAME
from .providers import load_config, load_providers

MAX_PCM = MAX_SEGMENT_FRAMES * FRAME
MAX_REQUEST = 4 * ((MAX_PCM + 2) // 3) + 4096
MAX_RESTART_DELAY = 60


class PhraseError(RuntimeError):
    """One phrase failed; the worker stays healthy."""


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
            try:
                reply = ("result", infer_result(providers, route, pcm))
            except Exception:
                # Never forward provider text: it may quote the phrase or paths.
                reply = ("failed",)
            results.put(reply, timeout=2)
    except BaseException:
        try: results.put(("error",), timeout=1)
        except queue.Full: pass


class MobileInference:
    def __init__(self, config=None, *, providers=None, deadline=20):
        self.providers = providers  # explicit injection for isolated contract tests
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vox-mobile")
        self.deadline = deadline
        self.active = 0
        self.config = None
        self.closed = threading.Event()
        self.restarting = False
        self.lock = threading.Lock()
        self.worker = self.requests = self.results = None
        if providers is None:
            cfg, _ = load_config(config)
            if cfg.get("profile", "local") != "local":
                raise ValueError("Mobile private-host inference must use a local profile")
            self.config = str(config)
            try:
                self._spawn()
            except BaseException:
                self.close()
                raise

    def _spawn(self):
        ctx = mp.get_context("spawn")
        self.requests = ctx.Queue(1)
        self.results = ctx.Queue(1)
        self.worker = ctx.Process(target=model_worker, args=(self.config, self.requests,self.results),daemon=True)
        self.worker.start()
        if self._ready(time.monotonic() + 120) != ("ready",):
            raise RuntimeError("Private inference model initialization failed")

    def _ready(self, limit):
        """Wait for the model to load, giving up at once when closing."""
        while True:
            try:
                return self.results.get(timeout=0.5)
            except queue.Empty:
                if self.closed.is_set() or time.monotonic() > limit:
                    raise RuntimeError("Private inference model initialization failed") from None

    def _infer(self, route, pcm):
        if self.closed.is_set() or self.restarting:
            raise RuntimeError("Private inference unavailable")
        if self.providers is not None:
            return infer_result(self.providers,route,pcm)
        try:
            self.requests.put((route,pcm), timeout=1)
            reply = self.results.get(timeout=self.deadline)
        except Exception:
            self._recover()  # hung or dead worker
            raise RuntimeError("Private inference worker failed") from None
        if reply[0] == "failed":
            raise PhraseError("Private inference rejected the phrase")
        if reply[0] != "result":
            self._recover()
            raise RuntimeError("Private inference worker failed")
        return reply[1]

    def _recover(self):
        """Replace a broken worker without blocking the request that found it."""
        with self.lock:
            if self.closed.is_set() or self.restarting:
                return
            self.restarting = True
        self._release()
        threading.Thread(target=self._respawn, daemon=True).start()

    def _respawn(self):
        delay = 1
        while not self.closed.wait(delay):
            try:
                self._spawn()
                break
            except Exception:
                self._release()
                delay = min(delay * 2, MAX_RESTART_DELAY)
        if self.closed.is_set():
            self._release()
        self.restarting = False

    def _stop_worker(self):
        worker = self.worker
        if worker is not None and worker.is_alive():
            worker.terminate()
            worker.join(2)
            if worker.is_alive():worker.kill();worker.join(2)

    def _release(self):
        self._stop_worker()
        for channel in (self.requests,self.results):
            if channel is not None:
                channel.cancel_join_thread();channel.close()

    async def run(self, route, pcm):
        if self.closed.is_set() or self.restarting or self.active >= 2:
            raise RuntimeError("Private inference busy or unavailable")
        self.active += 1
        loop = asyncio.get_running_loop()

        def settled(_job):
            try:
                loop.call_soon_threadsafe(self._free_slot)
            except RuntimeError:  # the event loop is already closed
                pass

        try:
            job = self.executor.submit(self._infer, route, pcm)
        except BaseException:
            self._free_slot()
            raise
        # The slot is held until the job settles, not until the caller gives up.
        job.add_done_callback(settled)
        future = asyncio.wrap_future(job)
        try:
            # The thread applies its own deadline to the worker, so a timeout or
            # a disconnected caller never has to tear the worker down here.
            return await asyncio.wait_for(asyncio.shield(future), self.deadline)
        finally:
            if not future.done():
                job.cancel()  # only a job that has not started yet
                future.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)

    def _free_slot(self):
        self.active -= 1

    def close(self):
        idle = not self.restarting and not self.active
        self.closed.set()
        if idle and self.worker is not None and self.worker.is_alive():
            # Give an idle model process time to release native inference resources.
            try:
                self.requests.put_nowait(None)
                self.worker.join(3)
            except (queue.Full, ValueError):
                pass
        self.executor.shutdown(wait=False, cancel_futures=True)
        self._release()
