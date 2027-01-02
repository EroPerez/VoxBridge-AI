import os
import io
import json
import queue
import time
from contextlib import redirect_stdout
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import Mock
from voxbridge.pipeline import Route,Segmenter,process
from voxbridge.providers import Flite,Providers,ProviderError,wav_bytes,decode_audio,load_providers
from voxbridge.live import LiveProcessor

ROOT=Path(__file__).resolve().parents[1]
class PipelineTests(unittest.TestCase):
    def test_phrase_and_silence(self):
        s=Segmenter()
        voiced=struct.pack("<320h",*([1000]*320))
        silence=bytes(640)
        for _ in range(10):self.assertIsNone(s.feed(voiced))
        for _ in range(19):self.assertIsNone(s.feed(silence))
        self.assertEqual(len(s.feed(silence)),30*640)
        for _ in range(25):self.assertIsNone(s.feed(silence))
    def test_forced_segment_limit(self):
        s=Segmenter()
        voiced=struct.pack("<320h",*([1000]*320))
        for _ in range(199):self.assertIsNone(s.feed(voiced))
        self.assertEqual(len(s.feed(voiced)),200*640)
    def test_configurable_segment_length(self):
        s=Segmenter(max_frames=50)  # one-second cap, adjustable per deployment
        voiced=struct.pack("<320h",*([1000]*320))
        for _ in range(49):self.assertIsNone(s.feed(voiced))
        self.assertEqual(len(s.feed(voiced)),50*640)
    def test_long_phrase_is_cut_at_the_limit_by_default(self):
        voiced=struct.pack("<320h",*([1000]*320));silence=bytes(640)
        s=Segmenter(max_frames=100)
        for i in range(99):self.assertIsNone(s.feed(silence if 70<=i<80 else voiced))
        self.assertEqual(len(s.feed(voiced)),100*640)
        self.assertEqual((s.data,s.tail_ms),([],0))
    def test_long_phrase_is_cut_in_the_quietest_stretch(self):
        voiced=struct.pack("<320h",*([1000]*320));silence=bytes(640)
        s=Segmenter(max_frames=100,cut_at_pause=True)
        for i in range(99):self.assertIsNone(s.feed(silence if 70<=i<80 else voiced))
        head=s.feed(voiced)
        self.assertEqual(len(head),75*640)  # the middle of the pause
        self.assertEqual((len(s.data),s.tail_ms),(25,600))  # 100 ms of pause + 500 carried
        # Nothing is lost: the rest opens the next phrase.
        self.assertEqual(head+s.flush(),voiced*70+silence*10+voiced*20)
    def test_cut_remainder_closes_on_silence(self):
        voiced=struct.pack("<320h",*([1000]*320));silence=bytes(640)
        s=Segmenter(max_frames=100,cut_at_pause=True)
        for i in range(100):s.feed(silence if 70<=i<80 else voiced)
        for _ in range(19):self.assertIsNone(s.feed(silence))
        self.assertEqual(len(s.feed(silence)),45*640)
    def test_short_last_word_after_a_cut_is_not_lost(self):
        voiced=struct.pack("<320h",*([1000]*320));silence=bytes(640)
        s=Segmenter(cut_at_pause=True)
        for i in range(199):self.assertIsNone(s.feed(silence if 185<=i<195 else voiced))
        head=s.feed(voiced)
        for _ in range(19):s.feed(silence)
        rest=s.feed(silence)
        self.assertEqual((head+rest).count(voiced),190)
        # Only a carried remainder may be that short: a new blip is still noise.
        for _ in range(5):s.feed(voiced)
        self.assertIsNone(s.flush())
    def test_cut_never_drops_a_short_first_word(self):
        voiced=struct.pack("<320h",*([1000]*320));silence=bytes(640)
        s=Segmenter(max_frames=20,cut_at_pause=True)
        for i in range(19):self.assertIsNone(s.feed(silence if 7<=i<12 else voiced))
        head=s.feed(voiced)
        self.assertEqual((head+(s.flush() or b"")).count(voiced),15)
    def test_carried_remainder_survives_reaching_the_limit_again(self):
        voiced=struct.pack("<320h",*([1000]*320));silence=bytes(640)
        s=Segmenter(max_frames=20,cut_at_pause=True)
        frames=[voiced]*8+[silence]*5+[voiced]*7+[silence]*40
        heard=[s.feed(frame) for frame in frames]+[s.flush()]
        self.assertEqual(b"".join(filter(None,heard)).count(voiced),15)
    def test_invalid_segment_length_rejected(self):
        for bad in (7,401,"x"):
            with self.assertRaises(ValueError):Segmenter(max_frames=bad)
    def test_configurable_silence_window(self):
        voiced=struct.pack("<320h",*([1000]*320))
        silence=bytes(640)
        s=Segmenter(silence_ms=200)  # 10 silent frames close the phrase
        for _ in range(10):self.assertIsNone(s.feed(voiced))
        for _ in range(9):self.assertIsNone(s.feed(silence))
        self.assertEqual(len(s.feed(silence)),20*640)
    def test_invalid_silence_window_rejected(self):
        for bad in (50,1500):
            with self.assertRaises(ValueError):Segmenter(silence_ms=bad)
    def test_processed_route_only_synthesized(self):
        p=Providers(Mock(),Mock(),Mock())
        p.asr.transcribe.return_value="Hola"
        p.translator.translate.return_value="Hello"
        p.tts.speak.return_value=bytes(640)
        self.assertEqual(process(p,bytes(640),Route("es","en","translate")),("Hola","Hello",bytes(640)))
        p.tts.speak.assert_called_once_with("Hello","en")
    def test_normalization_preserves_text(self):
        p=Providers(Mock(),Mock(),Mock())
        p.asr.transcribe.return_value="I have no blockers."
        p.tts.speak.return_value=bytes(640)
        process(p,bytes(640),Route("en","en","normalize"))
        p.translator.translate.assert_not_called()
        p.tts.speak.assert_called_once_with("I have no blockers.","en")
    def test_no_cloud_without_optin(self):
        with self.assertRaises(ProviderError):load_providers(ROOT/"configs/cloud.example.json")
    def test_invalid_languages(self):
        with self.assertRaises(ValueError):Route("en","es","normalize")
    def test_live_processed_never_passes_raw(self):
        proc=LiveProcessor.__new__(LiveProcessor)
        proc.routes=(Route("es","en","translate"),Route("en","es","captions"))
        proc.segmenters=[Segmenter(),Segmenter()]
        proc.json_events=False
        proc.stream_captions=False
        raw=struct.pack("<320h",*([1000]*320))
        self.assertEqual(proc.accept(0,raw),b"")
        self.assertEqual(proc.accept(1,raw),raw)
    def test_signal_levels_are_independent_and_reset(self):
        proc=LiveProcessor.__new__(LiveProcessor)
        proc.routes=(Route("es","en","translate"),Route("en","es","translate"))
        proc.segmenters=[Segmenter(),Segmenter()]
        proc.json_events=True
        proc.stream_captions=False
        proc.levels=[0,0]
        proc.last_levels=time.monotonic()-1
        proc.results=queue.Queue()
        proc.process=Mock()
        proc.process.is_alive.return_value=True
        proc.accept(0,struct.pack("<320h", *([-4096]*320)))
        proc.accept(1,bytes(640))
        output=io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(list(proc.drain()),[])
        event=json.loads(output.getvalue().removeprefix("VB_EVENT "))
        self.assertEqual(event,{"type":"levels","peaks":[4096,0]})
        self.assertEqual(proc.levels,[0,0])
    @unittest.skipUnless(hasattr(os,"memfd_create"),"requires Linux")
    def test_real_flite_audio(self):
        r=subprocess.run(["ffmpeg","-hide_banner","-filters"],capture_output=True,text=True)
        if " flite " not in r.stdout:self.skipTest("FFmpeg flite unavailable")
        pcm=Flite().speak("I have no blockers today.","en")
        self.assertGreater(len(pcm),16000)
        self.assertTrue(any(pcm))
        self.assertEqual(decode_audio(wav_bytes(pcm)),pcm)

if __name__=="__main__":unittest.main()
