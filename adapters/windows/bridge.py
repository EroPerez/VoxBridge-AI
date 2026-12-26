"""Windows live interpretation using the native WASAPI DLL and shared worker."""
import argparse
import ctypes as C
from pathlib import Path
import sys
import signal
import time

ROOT=Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from voxbridge.runtime import resources
from voxbridge.live import LiveProcessor
from voxbridge.pipeline import Route

FRAME=640
CAPACITY=16000*2*25

class WindowsAudio:
    def __init__(self,path,ids):
        self.lib=C.CDLL(str(path))
        e=C.c_void_p
        definitions={"vb_windows_create":([C.c_wchar_p]*4,e),"vb_windows_destroy":([e],None),
                     "vb_windows_step":([e],C.c_int),
                     "vb_windows_take":([e,C.c_int,C.POINTER(C.c_int16)],C.c_int),
                     "vb_windows_submit":([e,C.c_int,C.POINTER(C.c_int16)],C.c_int)}
        for name,(args,result) in definitions.items():
            fn=getattr(self.lib,name);fn.argtypes=args;fn.restype=result
        self.handle=self.lib.vb_windows_create(*ids)
        if not self.handle:raise RuntimeError("Cannot initialize selected WASAPI endpoints; check IDs and driver")
    def step(self):
        if self.lib.vb_windows_step(self.handle)!=0:raise RuntimeError("WASAPI stream failure")
    def take(self,ch):
        buf=(C.c_int16*320)()
        result=self.lib.vb_windows_take(self.handle,ch,buf)
        if result<0:raise RuntimeError("WASAPI capture failure")
        return bytes(buf) if result==1 else None
    def submit(self,ch,frame):
        if len(frame)!=FRAME:raise ValueError("Invalid playback frame")
        buf=(C.c_int16*320).from_buffer_copy(frame)
        result=self.lib.vb_windows_submit(self.handle,ch,buf)
        if result<0:raise RuntimeError("WASAPI playback failure")
        return result==1
    def close(self):
        if self.handle:self.lib.vb_windows_destroy(self.handle);self.handle=None

def loop(audio,processor,stopping=lambda:False,echo=None):
    from voxbridge.playback import PlaybackQueue
    from voxbridge.microphone import MicrophoneControl
    microphone=MicrophoneControl()
    pending=[PlaybackQueue(FRAME*8,0.3) if r.mode in ("original","captions") else PlaybackQueue(CAPACITY) for r in processor.routes]
    def clear_microphone():
        pending[0].clear()
        for _ in range(128):
            if audio.take(0) is None:break
    while not stopping():
        microphone.apply(processor,clear_microphone)
        for buffer in pending:buffer.check()
        audio.step()
        for ch in (0,1):
            for _ in range(8):
                frame=audio.take(ch)
                if frame is None:break
                pending[ch].extend(processor.accept(ch,echo.capture(frame) if echo is not None and ch==0 else frame))
        for item in processor.drain():
            ch,pcm=item
            # Pad only the end of one synthesized phrase to the native frame boundary.
            pending[ch].extend(pcm+bytes((-len(pcm))%FRAME),
                               phrase=getattr(item,"phrase",None))
        for ch in (0,1):
            while len(pending[ch])>=FRAME:
                frame=pending[ch].peek(FRAME)
                if not audio.submit(ch,frame):break
                if echo is not None and ch==1:echo.rendered(frame)
                pending[ch].consume(FRAME)
        time.sleep(.005)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("mic","call-speaker","send","headphones","config"):parser.add_argument("--"+key,required=True)
    parser.add_argument("--library",type=Path,default=resources()/"build/voxbridge-wasapi.dll")
    parser.add_argument("--my-language",choices=("en","es"),default="es")
    parser.add_argument("--their-language",choices=("en","es"),default="en")
    for mode in ("out-mode","in-mode"):
        parser.add_argument("--"+mode,choices=("original","captions","translate","normalize","mute"),default="translate")
    parser.add_argument("--confirm-processed-audio",action="store_true")
    parser.add_argument("--confirm-original-audio",action="store_true")
    parser.add_argument("--allow-cloud",action="store_true")
    parser.add_argument("--echo-delay-ms",type=int)
    parser.add_argument("--vad-silence-ms",type=int,default=400)
    parser.add_argument("--max-segment-ms",type=int,default=4000)
    parser.add_argument("--stream-captions",action="store_true")
    parser.add_argument("--show-captions",action="store_true")
    parser.add_argument("--json-events",action="store_true")
    a=parser.parse_args()
    if sys.platform!="win32":
        print("Windows WASAPI adapter requires Windows 10/11",file=sys.stderr);return 1
    if not a.confirm_processed_audio or ({"original","captions"}&{a.in_mode,a.out_mode} and not a.confirm_original_audio):
        print("Explicit audio routing authorization required",file=sys.stderr);return 1
    signal.signal(signal.SIGBREAK,signal.default_int_handler)
    p=audio=echo=None
    try:
        routes=(Route(a.my_language,a.their_language,a.out_mode),Route(a.their_language,a.my_language,a.in_mode,theirs=True))
        p=LiveProcessor(a.config,a.allow_cloud,routes,show_captions=a.show_captions,json_events=a.json_events,silence_ms=a.vad_silence_ms,stream_captions=a.stream_captions,max_segment_ms=a.max_segment_ms)
        audio=WindowsAudio(a.library,(a.mic,a.call_speaker,a.send,a.headphones))
        print("ACTIVE: selected endpoints, generated speech on processed routes. Ctrl+C to stop.",flush=True)
        if a.echo_delay_ms is not None:
            from voxbridge.echo import AcousticFilter
            echo=AcousticFilter(a.echo_delay_ms)
        loop(audio,p,echo=echo)
        return 0
    except KeyboardInterrupt:return 0
    except (RuntimeError,OSError,ValueError) as exc:print("VoxBridge:",exc,file=sys.stderr);return 1
    finally:
        try:
            if audio:audio.close()
        finally:
            if p:p.close()
            if echo:echo.close()
if __name__=="__main__":sys.exit(main())
