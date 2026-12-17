import pytest

from workers.anticipate import Prediction, hours_question


class Trace:
    def __init__(self):
        self.events = []

    def log(self, name, **kwargs):
        self.events.append(name)


@pytest.mark.parametrize(
    "text",
    [
        "When do you open a new account?",
        "What time do you open tomorrow?",
        "What time do you open, sorry I mean close?",
        "What time do you open on Sunday?",
        "What time do you close? Actually I want to book.",
        "When do you open the emergency room?",
        "I want to cancel an appointment",
        "When do you close at 4?",
    ],
)
def test_no_guess_on_new_context(text):
    assert hours_question(text) is None


def test_only_one_prediction_and_require_final_match():
    trace = Trace()
    p = Prediction(trace, True)
    assert p.update("When do you") == ("pass", "When do you")
    assert p.update("When do you close") == ("prepare", "What time do you close? Give only the time.")
    assert p.update("When do you close the front desk")[0] == "hold"
    assert (
        p.final("When do you close the front desk in the evening?")
        == "What time do you close? Give only the time."
    )
    assert trace.events == ["prediction_started", "raw_final", "prediction_accepted"]
    assert p.update("When do you open")[0] == "prepare"
    text = "When do you open? Actually, when do you close?"
    assert p.update(text)[0] == "cancel"
    assert p.update("When do you close")[0] == "pass"
    assert p.final(text) == text
    assert trace.events.count("prediction_discarded") == 1


def test_last_partial_word_never_authorizes_a_reply():
    p = Prediction(Trace(), True)
    p.update("What time do you open")
    assert p.update("What time do you open in per")[0] == "hold"
    assert p.update("What time do you open in person?")[0] == "hold"
    assert p.update("What time do you open in Peru?")[0] == "cancel"
    assert p.final("What time do you open in Peru?").endswith("Peru?")


def test_revision_at_commit_discards_and_control_uses_identical_prompt():
    a, b = Prediction(Trace(), True), Prediction(Trace(), False)
    for x in (a, b):
        x.update("When do you close?")
    assert a.pending and not b.pending
    assert (
        a.final("When do you open?")
        == b.final("When do you open?")
        == "What time do you open? Give only the time."
    )
    assert "prediction_discarded" in a.trace.events
