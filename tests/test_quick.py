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


def test_live_draft_accepts_a_provider_hint_but_never_changes_confirmed_words():
    draft = GeneralDraft(Mock())
    assert draft.update("My dog is called Mango.", eager=False)[0] == "pass"
    early = "What keeps a plane in the air"
    assert draft.update(early, eager=False)[0] == "pass"
    assert draft.update(early, eager=True) == ("prepare", early)
    assert draft.update(early, eager=True)[0] == "hold"
    changed = early + " during a storm?"
    assert draft.update(changed) == ("cancel", changed)
    assert draft.final(changed) == changed
