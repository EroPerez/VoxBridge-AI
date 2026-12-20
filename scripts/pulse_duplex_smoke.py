"""Real, isolated PulseAudio integration, using synthetic tones and zero hardware."""
import array
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time

ROOT=Path(__file__).resolve().parents[1]
RATE=16000

def tone(freq, seconds=4):
    return array.array("h",(int(7000*math.sin(2*math.pi*freq*i/RATE)) for i in range(int(RATE*seconds)))).tobytes()

def energy(pcm,freq):
    samples=array.array("h");samples.frombytes(pcm[:len(pcm)//2*2])
    if not samples:return 0
    # Goertzel over windows: silence and partial captures do not cancel phase.
    result=0
    for start in range(0,len(samples)-320,320):
        segment=samples[start:start+320]
        c=sum(x*math.cos(2*math.pi*freq*i/RATE) for i,x in enumerate(segment))
        s=sum(x*math.sin(2*math.pi*freq*i/RATE) for i,x in enumerate(segment))
        result+=c*c+s*s
    return result

def main():
    with tempfile.TemporaryDirectory(prefix="voxbridge-pulse-") as temp:
        path=Path(temp);os.chmod(path,0o700)
        runtime=path/"pulse";runtime.mkdir(mode=0o700)
        fifo=path/"microphone.fifo"
        server="unix:"+str(runtime/"native")
        env=dict(os.environ,XDG_RUNTIME_DIR=temp,PULSE_RUNTIME_PATH=str(runtime),PULSE_SERVER=server)
        children=[]
        def start(cmd,**kwargs):
            p=subprocess.Popen(cmd,env=env,cwd=ROOT,**kwargs)
            children.append(p)
            return p
        def pactl(*args):
            return subprocess.check_output(["pactl","--server",server,*args],env=env,text=True,timeout=4)
        def wait_until(fn,deadline=10):
            end=time.monotonic()+deadline
            while time.monotonic()<end:
                try:
                    value=fn()
                    if value:return value
                except (OSError,subprocess.SubprocessError):pass
                time.sleep(.1)
            raise RuntimeError("Pulse test setup did not become ready")
        try:
            daemon=start(["pulseaudio","-n","--daemonize=no","--exit-idle-time=-1",
                          "--log-target=file:"+str(path/"pulse.log"),
                          "--load=module-native-protocol-unix",
                          "--load=module-null-sink sink_name=test_headphones rate=16000 channels=1",
                          "--load=module-pipe-source source_name=test_mic file="+str(fifo)+" rate=16000 channels=1 format=s16le"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            wait_until(lambda: (runtime/"native").is_socket() and pactl("info"))
            bridge=start([sys.executable,"adapters/linux/bridge.py","start","--mic","test_mic","--headphones","test_headphones","--confirm-original-audio"],
                         stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1)
            lines=[]
            def collect():
                for line in bridge.stdout:lines.append(line)
            thread=threading.Thread(target=collect,daemon=True);thread.start()
            wait_until(lambda:any("Call speaker:" in line for line in lines),15)
            joined="".join(lines)
            mic=re.search(r"Call microphone: (\S+)",joined).group(1)
            speaker=re.search(r"Call speaker: (\S+)",joined).group(1)
            opts=["--server="+server,"--raw","--format=s16le","--rate=16000","--channels=1","--latency-msec=40"]
            def capture(device,dest):
                out=open(dest,"wb")
                p=start(["parec",*opts,"--device="+device],stdout=out,stderr=subprocess.DEVNULL)
                out.close();return p
            a=capture(mic,path/"out.pcm");b=capture("test_headphones.monitor",path/"in.pcm")
            time.sleep(.4)
            remote=start(["pacat",*opts,"--device="+speaker],stdin=subprocess.PIPE,stderr=subprocess.DEVNULL)
            def inject_mic():
                fd=os.open(fifo,os.O_WRONLY|os.O_NONBLOCK)
                try:
                    data=tone(700);offset=0
                    begin=time.monotonic();end=begin+8
                    while offset<len(data) and time.monotonic()<end:
                        # module-pipe-source forwards as fast as it is fed; pace like a real
                        # microphone, or the burst trips the bridge's stale-audio guard.
                        if offset>(time.monotonic()-begin)*RATE*2:time.sleep(.005);continue
                        try:offset+=os.write(fd,data[offset:offset+640])
                        except BlockingIOError:time.sleep(.005)
                    if offset!=len(data):raise RuntimeError("Microphone injection incomplete")
                finally:os.close(fd)
            errors=[]
            def mic_thread():
                try:inject_mic()
                except Exception as exc:errors.append(str(exc))
            feeder=threading.Thread(target=mic_thread);feeder.start()
            remote.communicate(tone(1200),timeout=10)
            feeder.join(10)
            if errors or feeder.is_alive():raise RuntimeError("Microphone fixture failed: "+str(errors))
            time.sleep(.6)
            for p in (a,b):p.terminate();p.wait(timeout=3)
            if bridge.poll() is not None:raise RuntimeError("Bridge stopped unexpectedly: "+"".join(lines))
            outgoing=(path/"out.pcm").read_bytes();incoming=(path/"in.pcm").read_bytes()
            for data,expected,other in ((outgoing,700,1200),(incoming,1200,700)):
                wanted=energy(data,expected);unwanted=energy(data,other)
                if wanted<1e10 or wanted<20*max(unwanted,1):
                    raise RuntimeError("Missing or crossed audio tones")
            bridge.send_signal(signal.SIGINT);bridge.wait(timeout=8)
            if bridge.returncode or "voxbridge_" in pactl("list","modules","short"):
                raise RuntimeError("Bridge failed to clean up session modules")
            print("Real isolated PulseAudio duplex tones and cleanup passed")
        finally:
            for p in reversed(children):
                if p.poll() is None:p.terminate()
            for p in reversed(children):
                try:p.wait(timeout=3)
                except subprocess.TimeoutExpired:p.kill();p.wait(timeout=3)
if __name__=="__main__":main()
