from unittest.mock import Mock

from workers.quick import GeneralDraft


def test_draft_is_private_and_never_invents_a_word():
    trace = Mock()
    draft = GeneralDraft(trace)
    q = "Do you handle bike repairs?"
    assert draft.update("Do you")[0] == "pass"
    assert draft.update("Do you handle...")[0] == "pass"
    assert draft.update(q) == ("prepare", q)
    assert draft.update(q) == ("hold", None)
    assert draft.update(q + " Actually,") == ("cancel", q + " Actually,")
    assert not draft.pending
    revision = "When does your shuttle leave?"
    assert draft.update(revision) == ("prepare", revision)
    assert draft.final("No, I meant the train.") == "No, I meant the train."
    assert not draft.pending
    trace.log.assert_called_with("prediction_discarded", text=revision)
    assert draft.update("Yes.") == ("prepare", "Yes.")
    assert draft.final("Yes.") == "Yes."
    trace.log.assert_called_with("prediction_accepted", text="Yes.")


def test_flapping_punctuation_has_a_per_turn_limit():
    draft = GeneralDraft(Mock())
    for _ in range(2):
        assert draft.update("Where?")[0] == "prepare"
        assert draft.update("Where")[0] == "cancel"
    assert draft.update("Where?")[0] == "pass"
    assert draft.final("Where?") == "Where?"
    assert draft.update("Where?")[0] == "prepare"
