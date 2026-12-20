import asyncio
from contextlib import suppress

import numpy as np
import pytest

from bench.end_confidence import digest, pack
from bench.phase_probe import OFFSETS, comparison, design, process, sensitivity
from tests.test_end_confidence import SOUND, engine, record, settle


@pytest.mark.asyncio
@pytest.mark.parametrize("delay", OFFSETS)
async def test_microphone_samples_and_actual_gate_have_identical_origin(delay):
    p = engine()
    p.input.offset_ms = delay
    reader = asyncio.create_task(p.observe())
    try:
        p.input.signal("StartOfTurn")
        await settle()
        await p.send(SOUND)
        p.input.signal("Update", "Is this open?", covered=(delay + 180) / 1000)
        await settle()
        await p.send(bytes(32 * 240))
        assert p.decoded_ms == 180
        assert p.floor.total == 440 and not p.input.forced
        p.input.signal("Update", "Is this open?", covered=(delay + 200) / 1000)
        await settle()
        await p.send(bytes(32 * 20))
        assert p.input.forced == [0] and p.decoded_ms == 200
        p.input.signal("EndOfTurn", "Is this open?", covered=(delay + 240) / 1000)
        await settle()
        assert p.final and p.floor.total == 460
        assert p.input.count == 460 * 32
    finally:
        reader.cancel()
        with suppress(asyncio.CancelledError):
            await reader


def test_counterbalanced_per_start_summaries_and_wrong_offsets():
    tape, cuts = pack([np.zeros(1600), np.ones(1920) / 10])
    old = dict(
        source={},
        lead_ms=400,
        tail_ms=3400,
        model="unit",
        blocks=[dict(name=n, cuts=cuts, sha256=digest(tape)) for n in ("a", "b")],
    )
    data = {k: (tape, [dict(text="a test", end_ms=100)] * 2) for k in ("a", "b")}
    plan, items = design(old, data)
    assert [r["threshold"] for r in plan["blocks"]] == [70, 80, 80, 70]
    events = []
    for block in plan["blocks"]:
        for key, (t, pad) in block["variants"].items():
            events.append(
                dict(
                    state="finished",
                    name=block["name"],
                    condition=key,
                    threshold=t,
                    offset_ms=pad,
                    connected_offset_ms=pad,
                    sent=digest(tape),
                    events=record(540),
                )
            )
    rows, streams = process(plan, items, events)
    assert len(streams) == 16 and len(rows) == 32
    assert {row["single_gate_ms"] for row in rows if row["index"] == 1} == {40}
    assert {r["opportunities"] for r in sensitivity(rows)} == {0, 4}
    assert {r["opportunity"] for r in comparison(rows) if r["group"] == "all"} == {2}
    events[0]["connected_offset_ms"] = 100
    with pytest.raises(ValueError, match="threshold or sample offset"):
        process(plan, items, events)
