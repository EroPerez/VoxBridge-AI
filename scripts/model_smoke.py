"""Real integrated model smoke test; requires explicit installed model bundle."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from voxbridge.providers import load_providers
from voxbridge.pipeline import process,Route

from voxbridge.runtime import data_root
ROOT=data_root()
def main():
    p=load_providers(ROOT/"configs/installed.example.json")
    # Spoken input is synthesized locally, with no user data or secrets.
    signal=p.tts.speak("Good morning. I have no blockers today.","en")
    text,translation,audio=process(p,signal,Route("en","es","translate"))
    if not text or not translation or not audio:raise RuntimeError("EN-ES integrated pipeline returned empty output")
    text2,translation2,audio2=process(p,audio,Route("es","en","translate"))
    if not text2 or not translation2 or not audio2:raise RuntimeError("ES-EN integrated pipeline returned empty output")
    print("Both real model directions emitted audio; semantic quality requires separate evaluation.")
if __name__=="__main__":main()
