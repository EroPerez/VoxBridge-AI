"""Phrase-level duplex processing, bounded and fail-closed."""
from collections import deque
from dataclasses import dataclass
import math
import struct
import time
from .providers import ProviderError

FRAME=640
MAX_SEGMENT_FRAMES=300  # six seconds
MIN_VOICE=8
SILENCE_FRAMES=20
MAX_RESULT=16000*2*25

@dataclass(frozen=True)
class Route:
    source:str
    target:str
    mode:str
    def __post_init__(self):
        if self.source not in ("en","es") or self.target not in ("en","es"):
            raise ValueError("Only en/es are currently supported")
        if self.mode not in ("original","captions","translate","normalize","mute"):
            raise ValueError("Invalid route mode")
        if self.mode=="normalize" and self.source!=self.target:
            raise ValueError("Pronunciation normalization requires matching languages")
        if self.mode=="translate" and self.source==self.target:
            raise ValueError("Translation requires different languages")

class Segmenter:
    def __init__(self,threshold=350):
        if not 1<=threshold<=32767:raise ValueError("Invalid VAD threshold")
        self.threshold=threshold
        self.pre=deque(maxlen=5)
        self.data=[]
        self.voiced=self.quiet=0
    def feed(self,frame):
        if len(frame)!=FRAME:raise ValueError("Expected 20ms PCM")
        samples=struct.unpack("<320h",frame)
        active=math.sqrt(sum(x*x for x in samples)/320)>=self.threshold
        if not self.data:
            if not active:
                self.pre.append(frame);return None
            self.data=list(self.pre);self.pre.clear()
        self.data.append(frame)
        self.voiced+=int(active)
        self.quiet=0 if active else self.quiet+1
        if self.quiet>=SILENCE_FRAMES or len(self.data)>=MAX_SEGMENT_FRAMES:
            return self.flush()
        return None
    def flush(self):
        data=b"".join(self.data) if self.voiced>=MIN_VOICE else None
        self.data.clear();self.pre.clear();self.voiced=self.quiet=0
        return data

def process(providers,pcm,route,metrics=None):
    metrics = {} if metrics is None else metrics
    if route.mode in ("original","mute"):return "", "", b""
    before=time.perf_counter()
    text=providers.asr.transcribe(pcm,route.source).strip()
    metrics["asr_ms"]=round((time.perf_counter()-before)*1000,1)
    if not text:return "", "", b""
    translated=text
    if route.target!=route.source:
        before=time.perf_counter()
        translated=providers.translator.translate(text,route.source,route.target)
        metrics["translation_ms"]=round((time.perf_counter()-before)*1000,1)
    audio=b""
    if route.mode in ("translate","normalize"):
        before=time.perf_counter()
        audio=providers.tts.speak(translated,route.target)
        metrics["tts_ms"]=round((time.perf_counter()-before)*1000,1)
        if not audio or len(audio)%2 or len(audio)>MAX_RESULT:raise ProviderError("Invalid TTS audio size")
    return text,translated,audio
