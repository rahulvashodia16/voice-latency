from types import SimpleNamespace

import pytest

from bench.note_reader import Span, direct, extract, policies, structural


def encoding():
    return SimpleNamespace(
        sequence_ids=[None, 0, None, None, 1, 1, 1, 1, None],
        offsets=[(0, 0), (0, 4), (0, 0), (0, 0), (0, 3), (4, 8), (8, 10), (11, 15), (0, 0)],
    )


def test_context_only_and_complete_words():
    # The query logit and final subword of the middle word cannot win.
    starts = [0, 500, 0, 0, 1, 3, 100, 6, 0]
    ends = [0, 500, 0, 0, 0, 100, 3, 5, 0]
    span = extract("The yellow coat", encoding(), starts, ends)
    assert (span.start, span.end, span.text) == (11, 15, "coat")
    assert span.null_margin == 11 and span.other_margin == 3


def test_invalid_encoding():
    with pytest.raises(ValueError):
        extract("The yellow coat", encoding(), [0] * 10, [0] * 9)
    with pytest.raises(ValueError):
        extract("The yellow coat", encoding(), [float("inf")] * 9, [0] * 9)
    with pytest.raises(ValueError):
        extract("red", encoding(), [0] * 9, [0] * 9)


def test_abstention_and_disagreement():
    n = "The contact is Jamie Fox."
    q = "Who is the contact?"
    span = Span(15, 24, "Jamie Fox", 8, 3)
    assert policies(n, q, span, "Jamie Fox.")["agreement"] == "Jamie Fox"
    assert not policies(n, q, span, "Taylor Fox")["agreement"]
    assert not policies(n, q, Span(15, 24, "Jamie Fox", 1, 3), "Jamie Fox")["agreement"]
    assert not policies(n, q, Span(15, 24, "Jamie Fox", -8, 3), "Jamie Fox")["reader"]
    assert not policies(n, q, None, "Jamie Fox")["bounded"]
    assert structural(n, q) == "Jamie Fox"
    assert not structural(n + " The contact is Eli.", q)
    assert not structural(n + " Except during summer.", q)


@pytest.mark.parametrize(
    "q",
    [
        "Tell me more.",
        "What's their number?",
        "How many rooms and which dates?",
        "What time if the train is late?",
        "Who is it?",
        "Who, sorry, which worker?",
        "What color? What size?",
        "Can you book a tour?",
        "Where does that end?",
    ],
)
def test_no_dependent_followups_or_multiple_questions(q):
    assert not direct(q)
