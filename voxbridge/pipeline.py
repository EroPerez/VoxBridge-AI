"""Phrase-level duplex processing, bounded and fail-closed."""
from collections import deque
from dataclasses import dataclass
import math
import struct
import time
from .providers import ProviderError

FRAME=640
MAX_SEGMENT_FRAMES=200  # four seconds: bounded phrase length keeps latency predictable
CUT_SEARCH_FRAMES=100  # how far back from that limit to look for a pause (2 s, at most half)
CUT_PAUSE_FRAMES=10  # width of the quietest stretch looked for (200 ms)
MIN_VOICE=8
SILENCE_FRAMES=20       # default trailing silence: 400 ms (20 ms frames)
MAX_RESULT=16000*2*25
NO_ORIGINAL="—"  # neither the speech-to-speech server nor a local transcriber gave one

@dataclass(frozen=True)
class Route:
    source:str
    target:str
    mode:str
    theirs:bool=False  # True for the incoming (interlocutor) route

    def __post_init__(self):
        if self.source not in ("en","es") or self.target not in ("en","es"):
            raise ValueError("Only en/es are currently supported")
        if self.mode not in ("original","captions","translate","normalize","mute"):
            raise ValueError("Invalid route mode")
        if self.mode=="normalize" and self.source!=self.target:
            raise ValueError("Pronunciation normalization requires matching languages")
        if self.mode=="translate" and self.source==self.target:
            raise ValueError("Translation requires different languages")


def route_tts(providers,route):
    """Synthesis voice for a route.

    A cloned voice is reserved for the user's outgoing route: the incoming
    route prefers the profile's neutral piper voice when the clone profile
    carries one, so the received translation never sounds like the user.
    Profiles without a neutral voice keep the single-voice behavior.
    """
    if route.theirs:
        neutral=getattr(providers,"tts_neutral",None)
        if neutral is not None:return neutral
    return providers.tts

class Segmenter:
    """VAD phrase segmentation with a configurable trailing-silence window.

    ``silence_ms`` trades responsiveness against cut-offs: a shorter window
    dispatches phrases sooner after the speaker pauses, but intra-phrase
    pauses longer than the window split the phrase. Range 100–1000 ms.

    ``max_frames`` bounds the phrase length (default four seconds); a longer
    utterance is force-flushed so latency stays predictable. With
    ``cut_at_pause`` the cut instead falls in the quietest recent stretch and
    the audio after it opens the next phrase: fewer split words, but that audio
    waits for the next phrase, so only recognisers that need it ask for it.

    With a ``detector`` (speech probability) a frame counts as speech only when
    it is both loud enough and recognised as a voice, so noise and music no
    longer open or prolong a phrase. ``tail_ms`` is the trailing silence of the
    last flushed phrase: the time already spent before it could be dispatched.
    """

    def __init__(self,threshold=350,silence_ms=SILENCE_FRAMES*20,max_frames=MAX_SEGMENT_FRAMES,detector=None,cut_at_pause=False):
        if not 1<=threshold<=32767:raise ValueError("Invalid VAD threshold")
        if not 100<=silence_ms<=1000:raise ValueError("VAD silence window must be 100–1000 ms")
        if not isinstance(max_frames,int) or not MIN_VOICE<=max_frames<=400:
            raise ValueError("Segment length must be 8–400 frames")
        self.threshold=threshold
        self.silence_frames=max(1,silence_ms//20)
        self.max_frames=max_frames
        self.cut_at_pause=cut_at_pause
        self.pre=deque(maxlen=5)
        self.data=[]
        self.levels=[]  # (is speech, energy) of each frame in data
        self.voiced=self.quiet=0
        self.carried=False  # data is the rest of a phrase that was cut
        self.tail_ms=0
        self.detector=detector
        if detector is not None:detector.reset()
    def feed(self,frame):
        if len(frame)!=FRAME:raise ValueError("Expected 20ms PCM")
        samples=struct.unpack("<320h",frame)
        energy=math.sqrt(sum(x*x for x in samples)/320)
        active=energy>=self.threshold
        if self.detector is not None:
            # Fed every frame, loud or not: its state follows the whole stream.
            speech=self.detector(frame)
            active=active and speech
        if not self.data:
            if not active:
                self.pre.append(frame);return None
            self.data=list(self.pre);self.pre.clear()
            self.levels=[(False,0.0)]*len(self.data)
        self.data.append(frame)
        self.levels.append((active,energy))
        self.voiced+=int(active)
        self.quiet=0 if active else self.quiet+1
        if self.quiet>=self.silence_frames:return self.flush()
        if len(self.data)>=self.max_frames:return self._cut() if self.cut_at_pause else self.flush()
        return None
    def _cut(self):
        """Emit up to the quietest recent stretch and keep the rest."""
        end=len(self.data)
        span=min(CUT_PAUSE_FRAMES,self.max_frames//4)
        first=max(span,end-min(CUT_SEARCH_FRAMES,self.max_frames//2))
        def loudness(at):  # the latest of equally quiet points wins
            around=self.levels[at-span//2:at+span-span//2]
            return sum(active for active,_ in around),sum(energy for _,energy in around),-at
        at=min(range(first,end-(span-span//2)+1),key=loudness,default=end)
        if loudness(at)[:2]>=loudness(end-(span-span//2))[:2]:at=end  # nothing quieter
        if not self.carried and 0<sum(active for active,_ in self.levels[:at])<MIN_VOICE:
            at=end  # too short to keep on its own
        accepted=self.carried or self.voiced>=MIN_VOICE  # still true for a remainder cut again
        head,self.data=self.data[:at],self.data[at:]
        levels,self.levels=self.levels[:at],self.levels[at:]
        spoken=sum(active for active,_ in levels)
        self.voiced-=spoken
        self.quiet=min(self.quiet,len(self.data))
        self.carried=accepted and self.voiced>0
        pause=next((i for i,(active,_) in enumerate(reversed(levels)) if active),len(levels))
        self.tail_ms=(pause+len(self.data))*20  # since the last speech that was sent
        return b"".join(head) if spoken and accepted else None
    def flush(self):
        # The rest of a cut phrase is kept however short: it may be the last word.
        data=b"".join(self.data) if self.voiced>=(1 if self.carried else MIN_VOICE) else None
        self.tail_ms=self.quiet*20
        self.data.clear();self.levels.clear();self.pre.clear();self.voiced=self.quiet=0
        self.carried=False
        return data

def _speech_server(providers,pcm,route,metrics):
    """(original, translated, audio) through a speech-to-speech server."""
    before=time.perf_counter()
    audio=b""
    if route.mode=="translate":
        heard,translated,audio=providers.s2s.translate_speech(pcm,route.target,route.source)
    else:
        heard,translated=providers.s2s.translate_text(pcm,route.target,route.source)
    metrics["s2st_ms"]=round((time.perf_counter()-before)*1000,1)
    if not translated:return "", "", b""
    if len(audio)%2 or len(audio)>MAX_RESULT or (route.mode=="translate" and not audio):
        raise ProviderError("Invalid TTS audio size")
    original=translated if route.source==route.target else heard or NO_ORIGINAL
    fillers=getattr(providers,"fillers",None)
    if route.source!=route.target and providers.asr is not None:
        before=time.perf_counter()
        original=providers.asr.transcribe(pcm,route.source).strip() or NO_ORIGINAL
        metrics["asr_ms"]=round((time.perf_counter()-before)*1000,1)
    if route.source!=route.target and fillers is not None and original!=NO_ORIGINAL:
        # Captions only: the server audio is already synthesized.
        original=fillers.strip(original,route.source) or original
    return original,translated,audio

def _require_stages(providers,route):
    missing=providers.asr is None or (route.mode=="normalize" and providers.tts is None)
    if missing:raise ProviderError("El perfil de voz a voz necesita transcripción y voz para normalizar la pronunciación")

def process(providers,pcm,route,metrics=None):
    metrics = {} if metrics is None else metrics
    if route.mode in ("original","mute"):return "", "", b""
    if providers.s2s is not None:
        if route.mode!="normalize" and (route.source!=route.target or providers.asr is None):
            return _speech_server(providers,pcm,route,metrics)
        _require_stages(providers,route)
    before=time.perf_counter()
    text=providers.asr.transcribe(pcm,route.source).strip()
    metrics["asr_ms"]=round((time.perf_counter()-before)*1000,1)
    fillers=getattr(providers,"fillers",None)
    if fillers is not None:text=fillers.strip(text,route.source)
    if not text:return "", "", b""
    translated=text
    if route.target!=route.source:
        before=time.perf_counter()
        translated=providers.translator.translate(text,route.source,route.target)
        metrics["translation_ms"]=round((time.perf_counter()-before)*1000,1)
        if fillers is not None:
            cleaned=fillers.strip(translated,route.target)
            translated=cleaned or translated
    audio=b""
    if route.mode in ("translate","normalize"):
        before=time.perf_counter()
        audio=route_tts(providers,route).speak(translated,route.target)
        metrics["tts_ms"]=round((time.perf_counter()-before)*1000,1)
        if not audio or len(audio)%2 or len(audio)>MAX_RESULT:raise ProviderError("Invalid TTS audio size")
    return text,translated,audio

def process_stream(providers,pcm,route,metrics=None,*,deadline=None):
    """Stream phrase interpretation as (original, translation, chunk) tuples.

    ``chunk`` is None once the text is ready (captions can render before any
    audio), then one synthesized PCM piece at a time as the local voice
    produces it. Providers without a streaming contract fall back to a single
    whole-audio chunk. Mirrors process() bounds: odd-sized or oversized audio
    and empty TTS output fail closed.
    """
    metrics = {} if metrics is None else metrics
    if route.mode in ("original","mute"):return
    if providers.s2s is not None:
        if route.mode!="normalize" and (route.source!=route.target or providers.asr is None):
            original,translated,audio=_speech_server(providers,pcm,route,metrics)
            if not translated:return
            if deadline is not None and time.monotonic()>deadline:return
            yield original,translated,None
            if audio:
                yield original,translated,audio
            return
        _require_stages(providers,route)
    before=time.perf_counter()
    text=providers.asr.transcribe(pcm,route.source).strip()
    metrics["asr_ms"]=round((time.perf_counter()-before)*1000,1)
    fillers=getattr(providers,"fillers",None)
    if fillers is not None:text=fillers.strip(text,route.source)
    if not text:return
    if deadline is not None and time.monotonic()>deadline:return
    translated=text
    if route.target!=route.source:
        before=time.perf_counter()
        translated=providers.translator.translate(text,route.source,route.target)
        metrics["translation_ms"]=round((time.perf_counter()-before)*1000,1)
        if fillers is not None:
            cleaned=fillers.strip(translated,route.target)
            translated=cleaned or translated
    if route.mode not in ("translate","normalize"):
        yield text,translated,None
        return
    tts=route_tts(providers,route)
    stream=getattr(tts,"speak_stream",None)
    if stream is None:
        yield text,translated,None
        before=time.perf_counter()
        audio=tts.speak(translated,route.target)
        metrics["tts_ms"]=round((time.perf_counter()-before)*1000,1)
        if not audio or len(audio)%2 or len(audio)>MAX_RESULT:raise ProviderError("Invalid TTS audio size")
        metrics["tts_first_ms"]=metrics["tts_ms"]  # one-shot synthesis: first audio is the whole phrase
        yield text,translated,audio
        return
    yield text,translated,None
    total=0
    before=time.perf_counter()
    for data in stream(translated,route.target):
        if not data:continue
        if len(data)%2:raise ProviderError("Invalid TTS audio size")
        total+=len(data)
        if total>MAX_RESULT:raise ProviderError("Invalid TTS audio size")
        metrics["tts_ms"]=round((time.perf_counter()-before)*1000,1)
        if "tts_first_ms" not in metrics:
            # Synthesis alone: time from the TTS request to its first PCM piece.
            metrics["tts_first_ms"]=round((time.perf_counter()-before)*1000,1)
        yield text,translated,data
    if not total:raise ProviderError("Invalid TTS audio size")
