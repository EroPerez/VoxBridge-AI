import unittest
from voxbridge.playback import PlaybackQueue

class PlaybackTest(unittest.TestCase):
    def test_partial_frames_and_bound(self):
        q=PlaybackQueue(10)
        q.extend(b"abcd");q.extend(b"ef")
        self.assertEqual(q.peek(5),b"abcde")
        q.consume(5)
        self.assertEqual(q.peek(8),b"f")
        self.assertEqual(len(q),1)
        with self.assertRaises(RuntimeError):q.extend(b"x"*10)
    def test_reject_queued_speech_before_start(self):
        clock=[0]
        q=PlaybackQueue(100,4,lambda:clock[0])
        q.extend(b"a"*10);q.consume(1)
        q.extend(b"b"*10)
        clock[0]=4.1
        with self.assertRaises(RuntimeError):q.peek(20)
    def test_started_long_phrase_allowed(self):
        clock=[0]
        q=PlaybackQueue(100,4,lambda:clock[0])
        q.extend(b"a"*10);q.consume(1)
        clock[0]=10
        self.assertEqual(q.peek(1),b"a")
