"""Transcript-free, fail-closed shadow probe for a *single* reversible hold.

A true result indicates what would have been preserved. The caller retains
control of playout, the primary transcript, and the hard wall-clock deadline.
All public times use the microphone clock. A new turn requires a new hold.
"""

from dataclasses import dataclass
from math import isfinite
from statistics import fmean

import numpy as np

from .detector import Stream
from .nasal import _nasal


@dataclass(frozen=True, slots=True)
class Result:
    reason: str
    onset: int = -1
    last_sound: int = -1
    bc: float = -1
    cont: float = -1
    max_floor: float = -1
    max_vad: float = -1
    network: bool = False
    high: bool = False
    nasal: bool = False
    quiet_tail: bool = False
    acoustic: bool = False
    final_joint: bool = False
    joint: bool = False


@dataclass(frozen=True, slots=True)
class Pending:
    index: int
    onset: int
    held: int
    covered: int


def _tail_ok(history, onset, last):
    """Check the unaccounted tail, including speech too soft for Floor.

    Measure noise *before* onset. Reject a sustained rise through the whole
    trailing interval rather than just the last few samples.
    """
    pre = [f.pcm for f in history if onset - 120 <= f.at < onset]
    tail = [f.pcm for f in history if f.at > last + 30]
    if len(pre) < 12 or len(tail) < 8:
        return False
    x = np.frombuffer(b"".join(pre + tail), "<i2").astype("d").reshape(-1, 160)
    levels = x.std(axis=1)
    limit = max(10.0, 3 * np.median(levels[: len(pre)]))
    # About -70 dBFS in a digitally silent room. Two 10 ms frames suffice.
    return bool((levels[len(pre) :] > limit).sum() < 2)


def _peak3(values):
    return max(sum(values[i : i + 3]) / 3 for i in range(len(values) - 2))


class Probe(Stream):
    """One instance per call. All provider metadata is explicit, never inferred."""

    def __init__(self, session, *, timings=None):
        super().__init__(session, timings=timings)
        self._pending = None
        self._next_screen = 0
        self.veto_at = None
        self.veto_reason = ""
        self._latest_index = -1
        self._latest_hold = -1
        self._claimed_through = -1

    @property
    def admissible(self):
        """Whether the current shadow hold is still eligible for a later final."""
        return self._pending is not None and self.veto_at is None

    def _veto(self, reason):
        if self.veto_at is None:
            self.veto_at = self.current
            self.veto_reason = reason

    def _screen(self):
        """First veto stands. Continue only for independent shadow controls."""
        if self.veto_at is not None:
            return
        self._next_screen = self.current + 80
        origin = self._pending.onset
        voice = [f.at for f in self.frames if f.at >= origin and f.voiced]
        last = voice[-1]
        if last - origin >= 560 or max(b - a for a, b in zip(voice, voice[1:], strict=False)) > 60:
            self._veto("duration_or_restart")
            return
        scores = [s.take for s in self.predictions if origin + 40 <= s.at <= last + 100]
        if len(scores) >= 3 and _peak3(scores) >= 0.55:
            self._veto("model_floor")
            return
        waveform = b"".join(f.pcm for f in self.frames if origin - 80 <= f.at <= last + 80)
        if not _nasal(waveform, final=False):
            self._veto("non_nasal")

    def cancel(self):
        if self._pending is not None:
            self._veto("invalidated")
            self._claimed_through = self.current
        self._pending = None

    def push(self, frame, *, at_ms, voiced, playing):
        try:
            super().push(frame, at_ms=at_ms, voiced=voiced, playing=playing)
        except Exception:
            self.cancel()
            raise
        if self._pending:
            p = self._pending
            if at_ms - p.onset >= 1200 or at_ms - p.held >= 1250 or playing:
                self.cancel()
            elif at_ms >= self._next_screen:
                self._screen()

    def _window(self, covered):
        return type(covered) is int and 0 <= self.current - covered <= 400

    def begin(self, index, covered, held):
        """May be considered only if the same output is actually held now.

        Pass held=None on a failed hold, expired timer or authorization loss.
        Return value is eligibility for observation, never a resume.
        """
        self.cancel()
        if type(index) is not int or index <= self._latest_index:
            return False
        self._latest_index = index
        if not self._window(covered) or type(held) is not int or not 0 <= held <= self.current:
            return False
        if held <= self._latest_hold:
            return False
        self._latest_hold = held
        candidates = [f for f in self.frames if f.voiced and covered - 500 <= f.at <= covered]
        if len(candidates) < 3 or covered - candidates[-1].at > 180:
            return False
        first = candidates[0]
        if not first.playing or first.at <= self._claimed_through or first.at > held:
            return False
        if self.current - first.at > 650:
            return False
        context = [f for f in self.frames if first.at - 120 <= f.at < first.at]
        if len(context) < 12 or any(f.voiced for f in context):
            return False
        if any(f.playing and f.at > held for f in self.frames):
            return False
        self.veto_at, self.veto_reason = None, ""
        self._pending = Pending(index, first.at, held, covered)
        self._screen()
        return True

    def _event(self, index, covered, held):
        p = self._pending
        return bool(
            p
            and type(index) is int
            and index == p.index
            and type(held) is int
            and held == p.held
            and self._window(covered)
            and covered >= p.covered
            and self.current - p.onset < 1200
            and self.current - held < 1250
        )

    def update(self, index, covered, held):
        if not self._event(index, covered, held):
            self.cancel()
            return False
        p = self._pending
        self._pending = Pending(index, p.onset, p.held, covered)
        return True

    def finish(self, index, covered, held):
        """Call once on the current primary final, passing fresh coverage."""
        if not self._event(index, covered, held):
            self.cancel()
            return Result("no_valid_hold")
        onset = self._pending.onset
        self._pending = None
        self._claimed_through = self.current
        history = list(self.frames)
        voiced = [f.at for f in history if f.at >= onset and f.voiced]
        last = voiced[-1]
        if last > covered or self.current - last < 110:
            return Result("uncovered_or_active", onset, last)
        if max(b - a for a, b in zip(voiced, voiced[1:], strict=False)) > 100:
            return Result("second_onset", onset, last)
        if not 90 <= last - onset <= 700:
            return Result("duration", onset, last)
        # Use only completed model chunks, including at most 100 ms of tail.
        rows = [p for p in self.predictions if onset + 40 <= p.at <= last + 100]
        if len(rows) < 6:
            return Result("missing_predictions", onset, last)
        bc = fmean(p.bc for p in rows[-6:])
        cont = fmean(p.cont for p in rows[-6:])
        max_floor = _peak3([p.take for p in rows])
        max_vad = _peak3([p.vad for p in rows])
        if not all(isfinite(x) for x in (bc, cont, max_floor, max_vad)):
            return Result("bad_score", onset, last)
        network = bc >= 0.70 and max_floor < 0.70 and max_vad >= 0.50
        high = network and bc >= 0.85
        pcm = b"".join(f.pcm for f in history if onset - 80 <= f.at <= last + 80)
        nasal = (
            last - onset < 560
            and max(b - a for a, b in zip(voiced, voiced[1:], strict=False)) <= 60
            and bool(_nasal(pcm, final=True))
        )
        quiet_tail = _tail_ok(history, onset, last)
        acoustic = nasal and quiet_tail
        final_joint = acoustic and network and cont >= 0.60 and max_floor < 0.55
        joint = final_joint and self.veto_at is None
        return Result(
            "scored",
            onset,
            last,
            bc,
            cont,
            max_floor,
            max_vad,
            network,
            high,
            nasal,
            quiet_tail,
            acoustic,
            final_joint,
            joint,
        )
