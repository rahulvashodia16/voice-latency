"""The explanatory table cannot redefine a useful response or drop failures."""

import pytest

from bench.study_paths import category, detail, shifts, summary_rows


def turn(**changes):
    row = dict(
        uid="sample",
        arm="text",
        worker="pipecat",
        index=1,
        success=False,
        recorded=True,
        aligned=True,
        first=1000,
        early=False,
        failures=[],
        quality=True,
        correct=True,
        ms=520.0,
        reviewed=True,
        opening=True,
        complete=True,
        safe=True,
        request="I said green.",
        question="I said cream.",
    )
    return row | changes


@pytest.mark.parametrize(
    "values,label",
    [
        (dict(central_success=True), "boundary_uncertain"),
        (dict(first=None, correct=False), "no_valid_alignment_or_start"),
        (dict(recorded=False, correct=False), "no_recording"),
        (dict(quality=False, correct=False), "content_or_playout"),
        (dict(failures=["provider_retry"], correct=False), "pipeline_or_eligibility"),
        (dict(early=True, correct=False), "premature"),
        (dict(), "useful_late"),
        (dict(success=True, ms=499.999), "useful_in_time"),
    ],
)
def test_original_gate_has_priority(values, label):
    assert category(turn(**values)) == label


def test_missing_offer_is_not_counted_as_an_asr_observation():
    missing = turn(
        recorded=False, quality=False, correct=False, request="", aligned=False, ms=None, reviewed=False
    )
    item = detail(missing, None)
    summary, stages = summary_rows([item])
    assert summary[0]["offered"] == 1 and summary[0]["measured_transcript"] == 0
    assert summary[0]["all_edits"] == summary[0]["all_reference"] == 3
    assert all(r["n"] == 0 for r in stages)


def test_earlier_speech_does_not_speed_up_paired_timing():
    normal = detail(turn(), dict(worker="pipecat", ms=520.0, selection=100))
    early = detail(
        turn(arm="combined", ms=-73.0, early=True, correct=False),
        dict(worker="pipecat", ms=-73.0, selection=50),
    )
    result = {r["stage"]: r for r in shifts([normal, early]) if r["worker"] == "both"}
    assert result["caller_ms"]["offered"] == 1 and result["caller_ms"]["n"] == 0
    assert result["selection"]["p50_ms"] == -50 and result["selection"]["faster"] == 1
    with pytest.raises(ValueError):
        shifts([normal, early, early])
    with pytest.raises(ValueError):
        shifts([normal, dict(early, index=2)])
