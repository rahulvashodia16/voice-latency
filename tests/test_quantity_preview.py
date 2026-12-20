"""Diagnostic spelling credit never supplies the key of a live draft."""

import pytest

from bench import quantity_preview as q


def case(*updates, enabled=True):
    data = []
    for t, text in updates:
        data.append(dict(
            event="partial" if text else "start", sample=t * 16, sent_samples=t * 16,
            at_ms=t, content=text,
        ))
    return dict(
        id=1, block=1, mode="v2-retry", diagnostics=[], events=data, end_ms=500,
        enabled=enabled, samples=16000, load=1, slip_ms=1,
    )


def test_numeric_spelling_is_insufficient_for_worker_reuse():
    row = q.compare(case((430, "Send 13.")), "Send thirteen.", "Send thirteen.")
    assert row["lexical_before"] and row["wording_different"] and not row["worker_final"]


@pytest.mark.parametrize("ignored", ["", "Send 30", "Send -13", "send 13"])
def test_a_restart_or_later_revision_withdraws_a_match(ignored):
    row = q.compare(case((400, "Send 13."), (520, ignored)), "Send thirteen.", "Send 13")
    assert row["worker_ever_before"] and not row["worker_final"]


@pytest.mark.parametrize("at", [499, 500, 619, 620])
def test_latest_exact_recovery_controls_timing(at):
    row = q.compare(case((410, "Five!"), (450, "Four"), (at, "Five?")), "Five.", "Five")
    assert row["worker_ever_before"] and row["worker_final"]
    assert row["worker_before"] == (at < 500)
    assert row["worker_120"] == (at < 620)


def test_a_wrong_primary_is_reported_separately():
    r = q.compare(case((420, "Five.")), "Nine.", "Five.")
    assert r["matched_wrong_words"] and not r["stable_both"]
    r = q.compare(case((420, "Five."), enabled=False), "Nine.", "Five.")
    assert not r["worker_final"] and r["worker_ever_before"]


def test_blank_primary_or_missing_pair_invalidates_the_comparison():
    with pytest.raises(ValueError):
        q.compare(case(), "Nine", "")
    with pytest.raises(ValueError):
        list(q.pairs([]))

