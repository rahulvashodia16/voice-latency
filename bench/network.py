"""Reproducible, optional impairments confined to the local SIP caller.

Schedules depend on packet index and direction, never the contents of the call.
All structured tests use the same timestamp-based 20 ms receiver, even clear.
"""

import asyncio
import audioop
import hashlib
import time
from collections import deque

import numpy as np

PROFILES = ("clear", "fixed", "jitter", "burst")


class PacketSchedule:
    def __init__(self, profile, seed, direction):
        if profile not in PROFILES or direction not in ("up", "down"):
            raise ValueError("Invalid packet schedule")
        self.profile = profile
        self.prefix = f"{seed}|{direction}|".encode()
        self.position = int.from_bytes(hashlib.sha256(self.prefix).digest()[:2], "big") % 137

    def delay(self, index):
        if self.profile == "clear":
            return 0
        if self.profile == "fixed":
            return 30
        a, b = hashlib.sha256(self.prefix + str(index).encode()).digest()[:2]
        # Occasional 45 ms extra delay allows reordering at a 20 ms cadence.
        # One adjacent pair per 137 packets is lost only on the burst profile.
        if self.profile == "burst" and (index + self.position) % 137 < 2:
            return None
        return 22 + a % 17 + (45 if b < 10 else 0)


class Link:
    """Simulate delivery using the event loop. No external destinations."""

    def __init__(self, profile, seed, direction, deliver):
        self.schedule = PacketSchedule(profile, seed, direction)
        self.deliver = deliver
        self.pending = set()
        self.fault = None
        self.stats = dict(
            offered=0,
            dropped=0,
            delivered=0,
            cancelled=0,
            peak_pending=0,
            scheduled_ms=0,
            extra_ms=0.0,
            max_extra_ms=0.0,
        )

    def check(self):
        if self.fault:
            raise RuntimeError("RTP delivery failed") from self.fault

    def submit(self, *args):
        self.check()
        stats = self.stats
        delay = self.schedule.delay(stats["offered"])
        stats["offered"] += 1
        if delay is None:
            stats["dropped"] += 1
            return
        if len(self.pending) >= 64:
            raise RuntimeError("Impaired path backpressure")
        stats["scheduled_ms"] += delay
        due = time.monotonic() + delay / 1000
        handle = None

        def release():
            self.pending.discard(handle)
            if self.fault:
                stats["cancelled"] += 1
                return
            extra = round(max(0, 1000 * (time.monotonic() - due)), 3)
            stats["extra_ms"] += extra
            stats["max_extra_ms"] = max(extra, stats["max_extra_ms"])
            try:
                self.deliver(*args)
                stats["delivered"] += 1
            except Exception as exc:
                self.fault = exc

        if not delay:
            release()
            self.check()
            return
        handle = asyncio.get_running_loop().call_later(delay / 1000, release)
        self.pending.add(handle)
        stats["peak_pending"] = max(stats["peak_pending"], len(self.pending))

    def close(self):
        self.stats["cancelled"] += len(self.pending)
        for handle in self.pending:
            handle.cancel()
        self.pending.clear()


class VoiceClock:
    """Report a received voiced packet only once its last sample was played."""

    def __init__(self):
        self.ends = deque()
        self.last = 0

    def heard(self, now):
        while self.ends and self.ends[0] <= now:
            self.last = self.ends.popleft()
        return self.last

    def mark(self, end):
        if self.ends and end < self.ends[-1]:
            # Reordering is bounded by the pending playout interval.
            self.ends.insert(next(i for i, x in enumerate(self.ends) if x > end), end)
        else:
            self.ends.append(end)


class Receiver(VoiceClock):
    """Place PCMU by its RTP timestamp. Late or lost media remains silence."""

    def __init__(self, pcm, stats):
        super().__init__()
        self.pcm = pcm
        self.origin = None
        self.play = 0
        self.recent = deque(maxlen=128)
        self.newest = -1
        self.stats = stats
        self.stats.update(late=0, duplicate=0, reordered=0, played=0, receiver_ms=20, packet_log=[])

    def receive(self, seq, stamp, payload, arrival):
        if self.origin is None:
            self.origin = stamp
            self.start = arrival + 160
        delta = ((stamp - self.origin + 2**31) % 2**32) - 2**31
        at = self.start + delta
        end = at + len(payload)
        log = self.stats["packet_log"]
        if (seq, stamp) in self.recent:
            self.stats["duplicate"] += 1
            log.append([seq, stamp, arrival, at, "duplicate"])
            return
        self.recent.append((seq, stamp))
        if delta < self.newest:
            self.stats["reordered"] += 1
        self.newest = max(self.newest, delta)
        if arrival > at or at < 0:
            self.stats["late"] += 1
            log.append([seq, stamp, arrival, at, "late"])
            return
        if end > len(self.pcm):
            raise RuntimeError("Receiver recording exhausted")
        samples = audioop.ulaw2lin(payload, 2)
        self.pcm[at:end, 1] = np.frombuffer(samples, "<i2")
        self.stats["played"] += 1
        log.append([seq, stamp, arrival, at, "accepted"])
        self.play = max(self.play, end)
        if audioop.rms(samples, 2) > 190:
            self.mark(end)


def inbound_delta(before, after):
    """Per-turn deltas for one stable inbound WebRTC audio stream."""
    if len(before) != 1 or len(after) != 1:
        return None
    start, end = before[0], after[0]
    if any(k not in start or start[k] != end.get(k) for k in ("peer", "id", "ssrc")):
        return None
    changes = {}
    for key in (
        "jitterBufferEmittedCount",
        "jitterBufferDelay",
        "jitterBufferTargetDelay",
        "jitterBufferMinimumDelay",
        "packetsReceived",
        "packetsLost",
        "packetsDiscarded",
        "concealedSamples",
        "concealmentEvents",
        "silentConcealedSamples",
        "insertedSamplesForDeceleration",
        "removedSamplesForAcceleration",
    ):
        if start.get(key) is None or end.get(key) is None:
            continue
        diff = end[key] - start[key]
        # Late packets may legitimately reduce cumulative loss.
        if diff < 0 and key != "packetsLost":
            return None
        changes[key] = diff
    n = changes.get("jitterBufferEmittedCount", 0)
    if not n or "jitterBufferDelay" not in changes:
        return None
    changes["residence_ms"] = round(1000 * changes["jitterBufferDelay"] / n, 3)
    return changes
