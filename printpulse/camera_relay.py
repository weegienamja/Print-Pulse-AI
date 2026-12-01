"""Share one original FLV stream per printer, including a decodable start for late viewers."""

import asyncio
import secrets
import time

MAX_TAG = 2 * 1024 * 1024
MAX_BACKLOG = 3 * 1024 * 1024


class CameraBusy(RuntimeError):
    pass


class Subscriber:
    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.queue = asyncio.Queue(maxsize=64)
        self.bytes = 0
        self.started = False
        self.closed = False

    def put(self, block):
        if self.closed:
            return
        if self.queue.full() or self.bytes + len(block) > MAX_BACKLOG:
            self.close()
            return
        self.queue.put_nowait(block)
        self.bytes += len(block)

    async def read(self):
        if self.closed and self.queue.empty():
            return None
        block = await self.queue.get()
        if block is not None:
            self.bytes -= len(block)
        return block

    def finish(self):
        self.closed = True
        if self.queue.empty():
            self.queue.put_nowait(None)

    def close(self):
        self.closed = True
        while not self.queue.empty():
            self.queue.get_nowait()
        self.bytes = 0
        self.queue.put_nowait(None)


class Feed:
    def __init__(self, device):
        self.device = device
        self.key = secrets.token_hex(20)
        self.connected = False
        self.subscribers = set()
        self.pending = bytearray()
        self.header = b""
        self.metadata = b""
        self.audio_config = b""
        self.video_config = b""
        self.group = bytearray()
        self.key_time = 0.0

    def beginning(self):
        return (
            self.header
            + self.metadata
            + self.audio_config
            + self.video_config
            + self.group
        )

    def subscribe(self, snapshot):
        dest = Subscriber(snapshot)
        self.subscribers.add(dest)
        if not snapshot and self.group and time.monotonic() - self.key_time < 4:
            dest.put(self.beginning())
            dest.started = True
        return dest

    def push(self, data):
        self.pending.extend(data)
        if not self.header:
            if len(self.pending) < 9:
                return
            size = int.from_bytes(self.pending[5:9], "big")
            if self.pending[:3] != b"FLV" or not 9 <= size <= 1024:
                raise ValueError("Invalid camera header")
            if len(self.pending) < size + 4:
                return
            self.header = bytes(self.pending[: size + 4])
            del self.pending[: size + 4]
        offset = 0
        while len(self.pending) - offset >= 11:
            length = int.from_bytes(self.pending[offset + 1 : offset + 4], "big")
            if length > MAX_TAG:
                raise ValueError("Oversized camera tag")
            end = offset + 15 + length
            if end > len(self.pending):
                break
            if int.from_bytes(self.pending[end - 4 : end], "big") != length + 11:
                raise ValueError("Invalid camera tag")
            self.publish(bytes(self.pending[offset:end]))
            offset = end
        if offset:
            del self.pending[:offset]

    def publish(self, tag):
        kind = tag[0]
        payload = memoryview(tag)[11:-4]
        keyframe = False
        if kind == 18:
            self.metadata = tag
        elif (
            kind == 8
            and len(payload) >= 2
            and payload[0] >> 4 == 10
            and payload[1] == 0
        ):
            self.audio_config = tag
        elif kind == 9 and len(payload) >= 2 and payload[0] & 15 == 7:
            if payload[1] == 0:
                if self.video_config != tag:
                    self.group.clear()
                self.video_config = tag
            else:
                keyframe = (
                    payload[0] >> 4 == 1 and payload[1] == 1 and bool(self.video_config)
                )
        if keyframe:
            self.group = bytearray(tag)
            self.key_time = time.monotonic()
        elif self.group:
            if (
                len(self.group) + len(tag) <= MAX_TAG
                and time.monotonic() - self.key_time < 4
            ):
                self.group.extend(tag)
            else:
                self.group.clear()
        for dest in self.subscribers:
            if dest.started:
                dest.put(tag)
            elif keyframe:
                dest.put(self.beginning())
                dest.started = True


class CameraHub:
    def __init__(self):
        self.feeds = {}

    def subscribe(self, device, snapshot=False):
        count = sum(
            1
            for feed in self.feeds.values()
            for dest in feed.subscribers
            if dest.snapshot == snapshot
        )
        if count >= (1 if snapshot else 3):
            raise CameraBusy("Camera busy")
        feed = next(
            (feed for feed in self.feeds.values() if feed.device == device), None
        )
        if feed is None:
            feed = Feed(device)
            self.feeds[feed.key] = feed
        return feed, feed.subscribe(snapshot)

    def leave(self, feed, dest):
        dest.close()
        feed.subscribers.discard(dest)
        if not feed.subscribers:
            self.feeds.pop(feed.key, None)

    def finish(self, feed):
        self.feeds.pop(feed.key, None)
        for dest in feed.subscribers:
            dest.finish()
