"""Descriptive voice delay budgets cannot award or alter study credit."""

import pytest

from bench.headroom import diagnostic, summarize


def example(gap=526, **kwargs):
    row = dict(uid="r", arm="combined", worker="livekit", index="2")
    offer = {**row, "index": 2, "ms": gap, "success": False, "correct": True}
    values = dict(
        caller_ms=gap,
        voice=480,
        release=481,
        permission=410,
        voice_wait=181,
        return_residual=gap - 481,
        outcome="useful_late",
    )
    return diagnostic(row | values | kwargs, offer)


def test_not_prediction_and_strict_boundary():
    batch = [
        example(526),
        example(527),
        example(600, permission=420),
        example(520, permission=490, release=491, return_residual=29),
    ]
    assert [r["screen"] for r in batch] == [
        "positive_budget",
        "positive_budget",
        "permission_too_late",
        "permission_too_late",
    ]
    assert batch[3]["exposed_ms"] == 0
    (entry,) = summarize(batch)
    assert entry["accepted_late"] == 4 and entry["near_27"] == 1
    assert entry["near_100"] == 2
    assert not {"success", "correct", "fast"} & set(entry)


def test_latest_requirement_wins():
    assert example(552, voice_wait=5)["screen"] == "submission_too_late"
    assert example(552, voice_wait=5, permission=470)["screen"] == "both_too_late"
    assert example(552, voice_wait=51)["screen"] == "rounding_boundary"
    assert example(520, voice_wait="")["screen"] == "insufficient_trace"
    assert example(520, voice_wait=-3)["screen"] == "ambiguous_audio_order"
    assert example(520, permission=503)["screen"] == "ambiguous_release_order"


def test_do_not_infer_gains_on_ineligible():
    assert example(outcome="premature")["screen"] == "outside_subset"
    with pytest.raises(ValueError, match="clock"):
        example(return_residual=62)
    with pytest.raises(ValueError, match="identity"):
        example(worker="pipecat")
    with pytest.raises(ValueError):
        example(490)
