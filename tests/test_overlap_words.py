import pytest

from bench.overlap_words import Additional, Conservative, Replace, extension
from workers.turn_policy import Planner


@pytest.mark.parametrize(
    ("primary", "local", "expected"),
    [
        ("When does the train", "does the train depart?", "When does the train depart"),
        (
            "Where does the train",
            "When does the train finally stop?",
            "Where does the train finally stop",
        ),
        ("When does the train", "When does the train depart?", None),
        ("When does the train", "Does the Train depart?", None),
        ("When does the train", "the train depart.", None),
        ("Where was the train", "train heading?", None),
        ("When is the flight", "the flight for the flight home?", None),
        ("When is the flight", "the flight departing this morning?", None),
        ("Does it start at five", "it start at six tomorrow?", None),
        ("What does the sign", "the sign [say]?", None),
    ],
)
def test_unique_literal_anchor(primary, local, expected):
    assert extension(primary, local) == expected


def test_private_hypothesis_is_neither_evidence_nor_voice_permission():
    base = Planner(coordinate=True)
    alternative = Additional(coordinate=True)
    for planner in (base, alternative):
        planner.observe("Where does the train", "primary", 2.0)
        out = planner.observe("When does the train stop?", "local", 2.15, segment=5)
    key = "Where does the train stop"
    assert out == (key, False)
    assert alternative.spent == 1
    assert alternative.latest == base.latest
    assert alternative.evidence.history == base.evidence.history
    assert not alternative.audible_candidate(key, quiet=200)
    for heard in (
        "Where does the train stop?",
        "When does the train stop?",
        "Where does the train stop next?",
    ):
        assert alternative.final(heard) == base.final(heard)
    alternative.refused(key)
    assert not alternative.started and alternative.spent == 0


@pytest.mark.parametrize("cls", [Additional, Conservative, Replace])
def test_resume_drops_anchor(cls):
    planner = cls(coordinate=True)
    planner.observe("Where does the train", "primary", 5.0)
    planner.resume()
    planner.observe("When does the train stop?", "local", 5.3, segment=5)
    assert "Where does the train stop" not in planner.started


def test_correction_capacity_and_repeated_evidence():
    p = Additional(coordinate=True, max_drafts=3)
    p.observe("Where does the train", "primary", 2.0)
    out = p.observe("When does the train stop?", "local", 2.2, segment=5)
    assert out and not out[1]
    p.observe("When does the train depart?", "local", 2.3, segment=5)
    assert p.spent == 1
    assert p.final("Where does the train depart?") not in p.started
    p.observe("Where does the train depart?", "primary", 2.4, confidence=0.9)
    assert p.final("Where does the train depart?") in p.started
