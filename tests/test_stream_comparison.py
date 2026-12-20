"""Do not reward an early correct guess that subsequently changed."""

import pytest

from bench.stream_comparison import ARMS, detail, schedule, summaries


def record(events, mode=ARMS[0], block=1):
    return dict(
        block=block,
        id=1,
        mode=mode,
        load=1,
        end_ms=1000,
        samples=16000,
        diagnostics=[],
        enabled=True,
        slip_ms=0.4,
        events=[
            dict(
                content=text,
                at_ms=at,
                sample=at * 16,
                sent_samples=at * 16,
                event="partial" if text else "start",
            )
            for at, text in events
        ],
    )


def test_final_segment_must_remain_exact_and_unchanged():
    r = detail(record([(800, "east"), (900, "west"), (1120, "east")]), "East?", "East?")
    assert r["early_end"] and r["exact_once"] and r["final_exact"]
    assert r["stable"] == 120 and not r["stable_120"] and not r["primary_early"]
    r = detail(record([(800, "East?"), (900, "west")]), "East?", "East?")
    assert r["primary_early"] and r["revised"] and not r["final_exact"]
    r = detail(record([(800, "East?"), (950, "")]), "East?")
    assert r["errors"] == 1 and r["revised"] and not r["final_exact"]
    r = detail(record([]), "East?")
    assert not r["exact_once"] and r["stable"] is None and r["errors"] == 1


def test_rolling_update_cannot_borrow_old_text():
    r = detail(record([(640, "How much"), (1070, "is it")]), "How much is it?")
    assert not r["exact_once"]
    r = detail(record([(930, "gate 8"), (990, "Gate eight.")]), "Gate eight?", "Gate eight?")
    assert r["stable"] == -70 and r["primary_match"] == -10 and r["errors"] == 0
    with pytest.raises(ValueError):
        detail(record([(2500, "East")]), "East")


def test_no_dropped_arms_or_ambiguous_repeats():
    for codec in ("PCM", "PCMU"):
        blocks = schedule("public", codec, 4)
        assert [b["mode"] for b in blocks] == [b["mode"] for b in blocks][::-1]
        assert len(blocks) == len(ARMS) * 2
        assert all(b["order"] == [3, 2, 1, 0] for b in blocks[len(ARMS) :])
    rows = [
        detail(record([(920, "Sea")] if s["mode"] == "nemotron" else [], s["mode"], s["block"]), "Sea")
        for s in schedule("public", "PCM", 1)
    ]
    table, changes = summaries(rows, 1)
    assert len(table) == 4
    match = next(r for r in changes if r["mode"] == "nemotron" and r["metric"] == "stable_end")
    assert match["wins"] == 2 and match["won_both_directions"] == 1 and match["losses"] == 0
    for incomplete in (rows[:-1], [*rows[:7], rows[0]]):
        with pytest.raises(ValueError):
            summaries(incomplete, 1)


def test_fresh_revision_during_longer_reset_included_through_trailing_silence():
    for at in (1451, 1500, 1560, 2000):
        r = detail(record([(900, "Sea"), (at, "Sky")]), "Sea", "Sky")
        assert r["events"] == 2 and r["early_end"] and r["revised"]
        assert not r["stable_end"] and not r["stable_120"] and not r["final_exact"]
        assert r["primary_match"] == at - 1000 and r["errors"] == 1
    r = detail(record([(940, "Old"), (1520, "True")]), "True")
    assert r["stable"] == r["first"] == 520 and r["errors"] == 0 and not r["stable_120"]
    with pytest.raises(ValueError):
        detail(record([(2001, "Sea")]), "Sea")


@pytest.mark.parametrize("text,limit", [("", 160), ("Sea", 450)])
def test_use_actual_sent_clock_and_fail_closed_on_disabled(text, limit):
    trial = record([(900, text)])
    event = trial["events"][0]
    event["sent_samples"] += limit * 16
    detail(trial, "Sea")
    event["sent_samples"] += 1
    with pytest.raises(ValueError, match="stale"):
        detail(trial, "Sea")
    event["sent_samples"] = event["sample"] - 1
    with pytest.raises(ValueError, match="Impossible"):
        detail(trial, "Sea")
    trial = record([(900, "Sea")])
    trial["enabled"] = False
    r = detail(trial, "Sea")
    assert r["early_end"] and not r["stable_end"] and not r["final_exact"]
    assert r["errors"] == 1


@pytest.mark.asyncio
async def test_paced_observer_binds_accepted_message_to_received_samples():
    import asyncio
    import time
    from types import SimpleNamespace

    from bench.preview_pace import Collector, trial

    trace = Collector()
    frame = dict(sample=8128, event="partial", transcript="Go")
    queue = asyncio.Queue()
    queue.put_nowait(("local", frame))
    rec = SimpleNamespace(
        trace=trace, count=2 * 8320, receive=queue.get, preview_asr="small", preview_enabled=True
    )
    task = asyncio.create_task(trace.watch(rec))
    await asyncio.sleep(0)
    rec.count = 64000
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    row = trial(rec, time.monotonic(), 8000, 1000, 16000, 0, 1)
    (e,) = row["events"]
    assert e["sample"] == 128 and e["sent_samples"] == 320
    assert "sent_samples" not in frame
