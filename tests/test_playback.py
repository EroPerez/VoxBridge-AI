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
        q.extend(b"x"*10)
        self.assertLessEqual(len(q),10)
        self.assertEqual(q.peek(8),b"f")
        q.consume(1)
        self.assertEqual(len(q),0)
        q.extend(b"x"*10)
        self.assertEqual(q.peek(10),b"x"*10)
    def test_stale_queued_speech_is_dropped_not_fatal(self):
        clock=[0]
        q=PlaybackQueue(100,4,lambda:clock[0])
        q.extend(b"a"*10);q.consume(1)
        q.extend(b"b"*10)
        clock[0]=4.1
        self.assertEqual(q.peek(20),b"a"*9)
        q.consume(9)
        self.assertEqual(len(q),0)
        self.assertEqual(q.dropped_bytes,10)
    def test_fresh_speech_survives_while_older_phrase_expires(self):
        clock=[0]
        q=PlaybackQueue(100,4,lambda:clock[0])
        q.extend(b"a"*10,phrase="old")
        clock[0]=2
        q.extend(b"b"*10,phrase="new")
        clock[0]=4.1
        self.assertEqual(q.peek(20),b"b"*10)
        self.assertEqual(len(q),10)
    def test_started_long_phrase_allowed(self):
        clock=[0]
        q=PlaybackQueue(100,4,lambda:clock[0])
        q.extend(b"a"*10);q.consume(1)
        clock[0]=10
        self.assertEqual(q.peek(1),b"a")
    def test_streamed_chunks_share_phrase_start_deadline(self):
        clock=[0]
        q=PlaybackQueue(100,4,lambda:clock[0])
        q.extend(b"aa",phrase="phrase")
        q.consume(1)
        clock[0]=3
        q.extend(b"bb",phrase="phrase")
        clock[0]=6
        # The phrase already started, so its later chunks must still play.
        self.assertEqual(q.peek(20),b"abb")
        q.consume(3)
        self.assertEqual(len(q),0)
    def test_expired_streamed_chunks_are_all_dropped(self):
        clock=[0]
        q=PlaybackQueue(100,4,lambda:clock[0])
        q.extend(b"aa",phrase="phrase")
        q.extend(b"bb",phrase="phrase")
        clock[0]=5
        self.assertEqual(q.peek(20),b"")
        self.assertEqual(len(q),0)
        q.extend(b"cc",phrase="phrase")
        self.assertEqual(len(q),0)
        self.assertEqual(q.dropped_bytes,6)
    def test_overflow_drops_oldest_unstarted_speech(self):
        clock=[0]
        q=PlaybackQueue(4,4,lambda:clock[0])
        q.extend(b"aa",phrase="playing")
        q.consume(1)
        q.extend(b"bb",phrase="queued")
        q.extend(b"cc",phrase="new")
        self.assertEqual(len(q),3)
        self.assertEqual(q.peek(20),b"acc")
        self.assertEqual(q.dropped_bytes,2)
    def test_overflow_preserves_started_phrase(self):
        clock=[0]
        q=PlaybackQueue(4,4,lambda:clock[0])
        q.extend(b"aaaa",phrase="playing")
        q.consume(1)
        q.extend(b"bb",phrase="new")
        self.assertEqual(q.peek(20),b"aaa")
        self.assertEqual(q.dropped_bytes,2)
    def test_oversized_chunk_is_dropped_without_stopping(self):
        q=PlaybackQueue(4)
        q.extend(b"x"*5)
        self.assertEqual(len(q),0)
        self.assertEqual(q.dropped_bytes,5)
        q.extend(b"ok")
        self.assertEqual(q.peek(4),b"ok")
    def test_consumed_bytes_are_not_replayed_but_pending_bytes_remain(self):
        # Reconnect keeps the same queue: already-played bytes were consumed and
        # must not be sent again; only not-yet-played bytes remain.
        q=PlaybackQueue(100)
        q.extend(b"hello",phrase="p1")
        self.assertEqual(q.peek(2),b"he")
        q.consume(2)
        self.assertEqual(q.peek(10),b"llo")
        q.consume(3)
        self.assertEqual(q.peek(10),b"")
        self.assertEqual(len(q),0)
