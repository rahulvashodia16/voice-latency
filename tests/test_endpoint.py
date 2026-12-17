import struct
from unittest.mock import Mock

import pytest

from workers.endpoint import QuietEnd

QUESTION = "When do you close if I want to come in person?"
QUIET = bytes(1280)
TALK = struct.pack("<640h", *([-1600, 0] * 320))


def test_manual_cue_needs_a_complete_question_and_silence_and_fires_once():
    draft = QuietEnd(Mock())
    assert not draft.request_end(QUIET)
    assert draft.update("When do you close")[0] == "prepare"
    for _ in range(20):
        assert not draft.request_end(QUIET)
    draft.update(QUESTION)
    assert not draft.request_end(TALK)
    assert not draft.request_end(QUIET)
    assert draft.request_end(QUIET)
    assert not draft.request_end(QUIET)
    assert draft.final(QUESTION).startswith("What time do you close")
    assert not draft.request_end(QUIET)
    assert draft.update(QUESTION)[0] == "prepare"
    for _ in range(15):
        assert not draft.request_end(QUIET)
    assert draft.request_end(QUIET)


@pytest.mark.parametrize("suffix", ["on Sundays?", "if I want to", "after midnight?", "in France?"])
def test_ambiguous_or_unfinished_ending_never_forces_a_boundary(suffix):
    draft = QuietEnd(Mock())
    draft.update(QUESTION)
    draft.update("When do you close the front desk " + suffix)
    for _ in range(24):
        assert not draft.request_end(QUIET)
    assert draft.update("Actually can I book a visit?")[0] == "cancel"
    assert not draft.pending
    assert draft.final("Can I book a visit?") == "Can I book a visit?"


def test_manual_cue_does_not_override_the_recognizer():
    draft = QuietEnd(Mock())
    draft.update(QUESTION)
    with pytest.raises(ValueError):
        draft.request_end(bytes(320))
    for _ in range(16):
        asked = draft.request_end(QUIET)
    assert asked and draft.pending
    correction = "I meant to ask about Thursday."
    assert draft.final(correction) == correction and not draft.pending
