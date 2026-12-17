from collections import Counter

import pytest

from bench.freeze import select
from bench.run import trial_list
from bench.stats import paired, summarize


def sample(key, worker, gap, **extra):
    row = dict(
        worker=worker,
        session_block=key,
        pair_id=key,
        trial_id=key,
        condition="A",
        clip_id="question",
        category="pause",
        valid=gap is not None and gap >= 0,
        first_speech_ms=gap,
        first_content_ms=gap,
        passed=gap is not None and 0 <= gap < 500,
        early=gap is not None and gap < 0,
        status="ok" if gap is not None else "silent",
    )
    row.update(extra)
    return row


def test_unanswered_stays_in_denominator():
    s = summarize([sample(1, "x", 450), sample(2, "x", None), sample(3, "x", -100)])
    assert (s["attempts"], s["valid_p50"], s["pass_pct"], s["early"]) == (3, 450, 33.33, 1)


def test_resample_whole_paired_blocks():
    rows = [
        sample(k, w, v)
        for k, x, y in [(1, 500, 530), (2, 1000, 1010), (3, None, 100)]
        for w, v in [("livekit", x), ("pipecat", y)]
    ]
    p = paired(rows)
    assert (p["median_ms"], p["pairs"], p["bootstrap_95_ms"]) == (20, 2, [10, 30])


def test_reject_faster_but_unsafe_configuration():
    parts = [
        sample(k, "w", gap, condition=c, clip_id=str(k))
        for c, gaps in [("A", [501, 505]), ("B1", [490, 490]), ("B2", [-5, 25])]
        for k, gap in enumerate(gaps)
    ]
    report = select(parts)
    assert report["conditions"]["w"] == "B1"
    assert report["screening"]["w"]["candidates"]["B2"]["added_cutoffs"] == ["0"]


def test_schedule_and_freeze():
    with pytest.raises(ValueError):
        trial_list("confirm")
    held = trial_list("confirm", dict(conditions={"pipecat": "B2", "livekit": "C1"}))
    assert len(trial_list("screen")) == 120 and len(trial_list("realtime_control")) == 36
    assert len(held) == 240 and len({r["clip_id"] for r in held}) == 24
    assert set(Counter(r["pair_id"] for r in held).values()) == {2}
    assert all(r["condition"] == ("B2" if r["worker"] == "pipecat" else "C1") for r in held)
