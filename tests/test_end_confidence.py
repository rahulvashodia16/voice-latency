import asyncio
import time
from contextlib import suppress

import numpy as np
import pytest

from bench.end_confidence import Probe, Trace, analyze, digest, pack, score
from workers.voice_input import Input


class Mic(Input):
    offset_ms = 0

    def __init__(self):
        super().__init__(None, None, None)
        self.forced = []

    async def force(self, index):
        self.forced.append(index)
        return True

    async def send(self, pcm, **kwargs):
        self.count += len(pcm)

    def signal(self, event, transcript="", turn=0, covered=0.2, confidence=0.5):
        self.emit(
            dict(
                event=event,
                turn_index=turn,
                transcript=transcript,
                trigger="model",
                end_of_turn_confidence=0.1,
                audio_window_end=covered,
                words=[dict(confidence=confidence) for _ in transcript.split()],
            )
        )


def engine(guard=False):
    trace = Trace(dict(events=[]))
    trace.start = time.monotonic()
    return Probe(Mic(), trace, guard)


SOUND = np.tile(np.array([-400, 500], dtype="<i2"), 160 * 10).tobytes()


async def settle():
    for _ in range(4):
        await asyncio.sleep(0)


@pytest.mark.asyncio
@pytest.mark.parametrize("guard,force", [(False, True), (True, False)])
async def test_calls_real_manual_policy(guard, force):
    p = engine(guard)
    reader = asyncio.create_task(p.observe())
    try:
        p.input.signal("StartOfTurn")
        await settle()
        await p.send(SOUND)
        p.input.signal("Update", "When does school start?")
        await settle()
        await p.send(bytes(32 * 240))
        assert p.input.forced == ([0] if force else [])
        assert p.input.count == len(SOUND) + 32 * 240
        p.input.signal("EndOfTurn", "When does school start?", covered=0.4)
        await settle()
        assert p.final and p.final.text == "When does school start?"
        assert not p.tasks
        assert [e["event"] for e in p.trace.record["events"]][-3:] == [
            "flux_trigger",
            "candidate",
            "minimum_pause",
        ]
    finally:
        reader.cancel()
        with suppress(asyncio.CancelledError):
            await reader


@pytest.mark.asyncio
async def test_resumed_speech_remains_withheld_and_next_request_is_independent():
    p = engine()
    reader = asyncio.create_task(p.observe())
    try:
        p.input.signal("StartOfTurn")
        await settle()
        await p.send(SOUND + SOUND)
        p.input.signal("EndOfTurn", "When does school start?")
        await settle()
        await p.send(bytes(32 * 600))
        assert p.selected and p.floor.resumed and not p.final
        p.input.signal("StartOfTurn", turn=1)
        await settle()
        assert not p.selected and not p.carry
        await p.send(SOUND + bytes(32 * 300))
        p.input.signal("EndOfTurn", "Where is the bus?", turn=1, covered=1.4)
        await settle()
        assert p.final.text == "Where is the bus?"
        rows = p.trace.record["events"]
        assert [e["turn"] for e in rows if e["event"] == "withheld"] == [0]
        assert [e["turn"] for e in rows if e["event"] == "minimum_pause"] == [1]
    finally:
        reader.cancel()
        with suppress(asyncio.CancelledError):
            await reader


def record(at):
    return [
        dict(event="flux_trigger", trigger="model", at=490),
        dict(event="candidate", text="A test.", turn=0, at=490),
        dict(event="minimum_pause", turn=0, at=at),
    ]


@pytest.mark.parametrize("at,opportunity", [(499, False), (500, True), (899.999, True), (900, False)])
def test_optimistic_time_boundaries(at, opportunity):
    item = analyze(record(at), "A test!", 500, True)
    assert bool(item["opportunity"]) == opportunity
    assert item["early"] == (at < 500)
    assert not analyze(record(at), "Not a test!", 500, True)["opportunity"]
    assert not analyze(record(at), "A test!", 500, False)["opportunity"]


def test_blank_split_cannot_pass_even_if_the_words_match():
    rows = record(630) + [dict(event="flux_trigger", trigger="timeout", at=817)]
    item = analyze(rows, "a test", 500, True)
    assert item["exact"] == item["splits"] == item["blank"] == 1
    assert not item["exact_ready"] and not item["opportunity"]


def test_microphone_independent_of_marks_and_missing_stream_counted():
    audio = np.array([0, 1, -1] * 123, dtype="float32")
    tape, cuts = pack([audio, audio])
    assert cuts[0][1] == cuts[1][0]
    assert len(tape) % 640 == 0
    assert tape[: len(tape) // 2] == tape[len(tape) // 2 :]
    plan = {
        "lead_ms": 400,
        "blocks": [
            dict(
                name="set",
                order=["a", "b"],
                sha256=digest(tape),
                cuts=cuts,
            )
        ],
    }
    turns = [dict(text="a test", end_ms=100)] * 2
    first = dict(state="finished", name="set", condition="a", events=record(619), sent=digest(tape))
    details, totals = score(plan, {"set": (tape, turns)}, [first])
    assert len(details) == 4 and totals[1]["n"] == totals[1]["missing"] == 2
    assert totals[0]["opportunity"] == 1 and totals[1]["opportunity"] == 0
    for bad in ([first, first], [dict(first, sent="wrong")]):
        with pytest.raises(ValueError):
            score(plan, {"set": (tape, turns)}, bad)
