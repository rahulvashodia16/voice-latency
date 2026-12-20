import json

import pytest

from bench.verified_trace import observe


def events(*names):
    return [dict(event=name, ns=i * 1000000) for i, name in enumerate(names)]


def test_does_not_borrow_checks_across_authority_boundaries():
    stream = events(
        "release",
        "history_gap",
        "selection",
        "draft_request",
        "source_check_started",
        "source_checked",
        "release",
        "continuation",
        "selection",
        "release",
    )
    row = observe(stream, True)
    assert row["release"] == 3 and row["checked_policy_after_gap_releases"] == 2
    assert row["missing_prior_check"] == 1 and json.loads(row["draft_to_check_ms"]) == [2.0]
    assert observe(stream, False)["missing_prior_check"] == 0


@pytest.mark.parametrize(
    "before", [[], ["draft_request", "draft_request"], ["draft_request", "continuation"]]
)
def test_unknown_or_ambiguous_elapsed_time_rejected(before):
    with pytest.raises(ValueError, match="Ambiguous"):
        observe(events("history_gap", *before, "source_checked"), True)


def test_coverage_requires_identifiable_gap_without_looking_into_next_turn():
    from bench.verified_trace import gap_path
    rows = events("speech_start", "selection", "continuation", "selection", "endpoint_abandoned",
                  "history_gap", "missed_question_sent", "speech_start", "selection", "release")
    rows[1].update(covered_ms=800)
    rows[3].update(covered_ms=1550)
    rows[4].update(covered_ms=1550, restart_ms=1570, reason="resumed")
    seen = gap_path(rows)
    assert seen["past_final_ms"] == 20 and seen["releases"] == 0
    assert seen["sent"] == 1 and seen["selections"] == 2
    with pytest.raises(ValueError, match="one independently"):
        gap_path(rows * 2)
    with pytest.raises(ValueError, match="Missing start"):
        gap_path(rows[1:])
    rows[4]["covered_ms"] = 1640
    with pytest.raises(ValueError, match="Cannot attribute"):
        gap_path(rows)
