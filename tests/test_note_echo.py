"""An unrelated word or an explicit spelling must keep its original evidence."""

import json

import pytest

from workers.answer import disputed_word
from workers.phonetics import NoteSounds
from workers.turn_policy import Planner, identity

NOTES = "Stephen runs the workshop. Steven checks the schedule."


def with_changes(final, earlier):
    planner = Planner(note_sounds=NoteSounds(NOTES))
    for source in ("local", "primary"):
        planner.evidence.observe(earlier, source)
    return planner.final(final)


def test_repeated_word_at_a_name_does_not_hide_a_real_phonetic_contrast():
    final = "Which workshop has Steven?"
    request = with_changes(final, "Which workshop has workshop?")
    assert json.loads(request)["transcript"] == identity(final)
    assert disputed_word(NOTES, identity(final), request) == "Which workshop has [stephen | steven]"


@pytest.mark.parametrize(
    "final, earlier, disputed",
    [
        ("Which workshop has Steven?", "Which greenhouse has Steven?", "greenhouse"),
        ("Which workshop has Steven?", "Which workshop has Stewart?", "stewart"),
        ("Which workshop has Steven with a V?", "Which workshop has workshop with a V?", "workshop"),
        (
            "Does Steven see the schedule or the workshop?",
            "Does Steven see the workshop or the workshop?",
            "workshop",
        ),
    ],
)
def test_prior_evidence_is_not_blanket_replaced(final, earlier, disputed):
    request = with_changes(final, earlier)
    assert json.loads(request)["other_hearing"] == disputed
    assert json.loads(request)["transcript"] == identity(final)
