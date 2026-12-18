import unittest
from voxbridge.pronunciation import Phone,align,decode_ctc

class PhonemeTest(unittest.TestCase):
    def test_ctc_repeat_blank_and_timestamps(self):
        try:import numpy as np
        except ImportError:self.skipTest("numpy not installed")
        vocab={0:"<pad>",1:"θ",2:"s"}
        logits=np.full((6,3),-10.,dtype=np.float32)
        logits[np.arange(6),[1,1,0,1,2,2]]=10
        result=decode_ctc(logits,vocab,0,120)
        self.assertEqual([x.token for x in result],["θ","θ","s"])
        self.assertEqual([(x.start_ms,x.end_ms) for x in result],[(0,40),(60,80),(80,120)])
    def test_phone_substitution_and_feedback(self):
        ref=[Phone(x,i*20,(i+1)*20,.9) for i,x in enumerate(["θ","ɪ","ŋ","k"])]
        got=[Phone(x,i*20,(i+1)*20,.8) for i,x in enumerate(["s","ɪ","ŋ","k"])]
        report=align(ref,got)
        self.assertEqual(report["phone_error_rate"],.25)
        self.assertEqual(report["alignment"][0]["kind"],"substitution")
        self.assertEqual(report["alignment"][0]["expected"]["token"],"θ")
    def test_empty_invalid(self):
        with self.assertRaises(ValueError):align([],[])
