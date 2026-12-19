"""Real integrated model smoke test; requires explicit installed model bundle."""
import sys
import argparse
from time import perf_counter
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from voxbridge.providers import load_providers
from voxbridge.pipeline import process,Route

from voxbridge.runtime import data_root
ROOT=data_root()
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=ROOT/"configs/installed.example.json")
    config = parser.parse_args().config
    start = perf_counter()
    p=load_providers(config)
    # Spoken input is synthesized locally, with no user data or secrets.
    signal=p.tts.speak("Good morning. I have no blockers today.","en")
    first = perf_counter()
    text,translation,audio=process(p,signal,Route("en","es","translate"))
    if not text or not translation or not audio:raise RuntimeError("EN-ES integrated pipeline returned empty output")
    second = perf_counter()
    text2,translation2,audio2=process(p,audio,Route("es","en","translate"))
    if not text2 or not translation2 or not audio2:raise RuntimeError("ES-EN integrated pipeline returned empty output")
    end = perf_counter()
    print(f"Benchmark · carga y voz inicial {(first-start)*1000:.0f} ms · EN → ES {(second-first)*1000:.0f} ms · ES → EN {(end-second)*1000:.0f} ms", flush=True)
    print("Both real model directions emitted audio; semantic quality requires separate evaluation.")
if __name__=="__main__":main()
