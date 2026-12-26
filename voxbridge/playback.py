"""Bounded PCM scheduler that drops stale speech instead of stopping audio."""
from collections import deque
import time


class _Phrase:
    __slots__ = ("created", "started", "dropped")

    def __init__(self, created):
        self.created = created
        self.started = False
        self.dropped = False


class PlaybackQueue:
    """Bounded playback FIFO sized in bytes.

    Audio that has not started playing before ``start_deadline`` is stale and
    discarded, as is the oldest not-yet-started audio when the backlog reaches
    ``limit``. Already-started phrases are allowed to finish. Streaming TTS
    chunks can share one phrase token so late chunks of a phrase that is
    already playing are never mistaken for a new stale phrase.
    """

    def __init__(self, limit, start_deadline=4.0, clock=time.monotonic):
        if limit < 0:
            raise ValueError("Playback queue limit must be non-negative")
        if start_deadline < 0:
            raise ValueError("Playback start deadline must be non-negative")
        self.limit = limit
        self.start_deadline = start_deadline
        self.clock = clock
        # Entry: [phrase, bytes, consumed offset]
        self.chunks = deque()
        self.size = 0
        self.dropped_bytes = 0
        self._last_token = None
        self._last_phrase = None

    def __len__(self):
        return self.size

    def clear(self):
        self.chunks.clear()
        self.size = 0
        self._last_token = self._last_phrase = None

    def _drop_phrase(self, phrase):
        if phrase.dropped:
            return
        phrase.dropped = True
        kept = deque()
        removed = 0
        for entry in self.chunks:
            if entry[0] is phrase:
                removed += len(entry[1]) - entry[2]
            else:
                kept.append(entry)
        self.chunks = kept
        self.size -= removed
        self.dropped_bytes += removed

    def _expire(self, now):
        stale = set()
        for phrase, _, _ in self.chunks:
            if (not phrase.started and not phrase.dropped and
                    now - phrase.created > self.start_deadline):
                stale.add(id(phrase))
                phrase.dropped = True
        if not stale:
            return
        kept = deque()
        removed = 0
        for entry in self.chunks:
            phrase = entry[0]
            if id(phrase) in stale:
                removed += len(entry[1]) - entry[2]
            elif phrase.dropped:
                removed += len(entry[1]) - entry[2]
            else:
                kept.append(entry)
        self.chunks = kept
        self.size -= removed
        self.dropped_bytes += removed

    def extend(self, data, phrase=None):
        if not data:
            return
        data = bytes(data)
        now = self.clock()
        self._expire(now)
        if phrase is not None and self._last_phrase is not None and phrase == self._last_token:
            owner = self._last_phrase
        else:
            owner = _Phrase(now)
            if phrase is not None:
                self._last_token = phrase
                self._last_phrase = owner
        if owner.dropped:
            self.dropped_bytes += len(data)
            return
        if len(data) > self.limit:
            self.dropped_bytes += len(data)
            return
        # Make room by discarding the oldest audio that has not started yet.
        # Never truncate a phrase already being played: if it alone leaves no
        # room, discard the incoming audio instead.
        while self.size + len(data) > self.limit:
            victim = next((entry[0] for entry in self.chunks
                           if not entry[0].started and not entry[0].dropped), None)
            if victim is None:
                self.dropped_bytes += len(data)
                return
            self._drop_phrase(victim)
        self.chunks.append([owner, data, 0])
        self.size += len(data)

    def check(self):
        self._expire(self.clock())

    def peek(self, count):
        self.check()
        if count <= 0:
            return b""
        data = bytearray()
        for _, chunk, offset in self.chunks:
            if len(data) >= count:
                break
            take = min(count - len(data), len(chunk) - offset)
            data.extend(chunk[offset:offset + take])
        return bytes(data)

    def consume(self, count):
        if not 0 <= count <= self.size:
            raise ValueError("Invalid playback consumption")
        self.size -= count
        while count:
            entry = self.chunks[0]
            entry[0].started = True
            available = len(entry[1]) - entry[2]
            if count >= available:
                count -= available
                self.chunks.popleft()
            else:
                entry[2] += count
                count = 0
