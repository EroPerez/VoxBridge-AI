"""Bounded PCM scheduler that rejects speech waiting too long to start."""
from collections import deque
import time

class PlaybackQueue:
    def __init__(self, limit, start_deadline=4.0, clock=time.monotonic):
        self.limit=limit
        self.start_deadline=start_deadline
        self.clock=clock
        self.chunks=deque()
        self.size=0

    def __len__(self):return self.size

    def extend(self, data):
        if not data:return
        if self.size+len(data)>self.limit:
            raise RuntimeError("Playback backlog exceeded capacity; session stopped")
        self.chunks.append([self.clock(),False,bytes(data)])
        self.size+=len(data)

    def check(self):
        now=self.clock()
        for created,started,_ in self.chunks:
            if not started and now-created>self.start_deadline:
                raise RuntimeError("Queued speech exceeded playback start deadline; session stopped")

    def peek(self,count):
        self.check()
        data=bytearray()
        for _,_,chunk in self.chunks:
            data.extend(chunk[:count-len(data)])
            if len(data)>=count:break
        return bytes(data)

    def consume(self,count):
        if not 0<=count<=self.size:raise ValueError("Invalid playback consumption")
        self.size-=count
        while count:
            entry=self.chunks[0]
            if count>=len(entry[2]):
                count-=len(entry[2])
                self.chunks.popleft()
            else:
                entry[1]=True
                entry[2]=entry[2][count:]
                count=0
