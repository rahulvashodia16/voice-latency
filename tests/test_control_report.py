"""The acoustic detector is never given the label table."""

import pytest

from bench import control_report as cr


def screen():
    actual = {"a": "a.wav", "b": "b.wav", "c": "a.wav"}
    labels = {
        "a": ("stop", "stop", "one"),
        "b": ("noise", "_silence_", None),
        "c": ("stop", "stop", "one"),
    }
    plan = {"inputs": actual.copy(), "bands": list(cr.BANDS)}
    rows = [
        dict(
            id=k,
            band=band,
            detected=k != "b",
            evaluations=int(k != "b"),
            sample_age_ms=200 if k != "b" else None,
            decoder_ms=1.0 if k != "b" else 0.0,
        )
        for k in actual
        for band in cr.BANDS
    ]
    return plan, rows, labels, actual


@pytest.mark.parametrize("which", ["missing", "duplicate", "changed", "labels", "order"])
def test_inputs_and_assignments_cannot_change(which):
    plan, rows, labels, actual = screen()
    if which == "missing":
        rows.pop()
    if which == "duplicate":
        rows[-1] = rows[0]
    if which == "changed":
        actual["a"] = "tamper"
    if which == "labels":
        labels.pop("c")
    if which == "order":
        plan["bands"].reverse()
    with pytest.raises(ValueError):
        cr.match(plan, rows, labels, actual)


@pytest.mark.parametrize(
    "field,invalid",
    [
        ("sample_age_ms", None),
        ("sample_age_ms", -1),
        ("sample_age_ms", float("nan")),
        ("sample_age_ms", True),
        ("detected", 1),
        ("decoder_ms", True),
        ("decoder_ms", float("inf")),
        ("decoder_ms", -1),
        ("evaluations", False),
        ("evaluations", 0),
    ],
)
def test_reject_invalid_result(field, invalid):
    plan, rows, labels, actual = screen()
    rows[0][field] = invalid
    with pytest.raises(ValueError):
        cr.match(plan, rows, labels, actual)


def test_exact_repeat_sensitivity_retains_each_codec_and_all_noise():
    plan, rows, labels, actual = screen()
    observed = cr.match(plan, rows, labels, actual)
    unique = cr.distinct(observed, actual)
    assert len(observed) == 6 and len(unique) == 4
    summary = {(r["band"], r["group"]): r for r in cr.breakdown(unique)}
    for band in cr.BANDS:
        assert summary[band, "stop"]["detected"] == 1
        assert summary[band, "all_other"]["clips"] == 1
        assert summary[band, "all_other"]["sessions"] == 0
        assert summary[band, "all_other"]["checked"] == 0
        assert summary[band, "noise"]["macro_rate"] is None


@pytest.mark.parametrize("field", ["speaker", "word", "detected"])
def test_inconsistent_copies_cannot_be_silently_dropped(field):
    plan, rows, labels, actual = screen()
    observed = cr.match(plan, rows, labels, actual)
    observed[-1][field] = False if field == "detected" else "different"
    with pytest.raises(ValueError):
        cr.distinct(observed, actual)
