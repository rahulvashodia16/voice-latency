from bench.draft_pacing import Offer
from bench.word_lead import Example, bounds, estimate, key, prompt, proposed, schedule


def example():
    return Example(
        "test",
        "run",
        "worker",
        1,
        "A short unrelated note",
        [
            Offer(-600, "local", "Where is the?"),
            Offer(-90, "primary", "Where is the courtyard?"),
            Offer(200, "end", "Where is the courtyard?"),
        ],
        "Where is the courtyard",
    )


def response(row, delta, ms=50):
    return {k: dict(elapsed=ms, delta=delta) for k in schedule([row])}


def test_one_word():
    assert proposed("Where is the", " courtyard?") == "Where is the courtyard"
    assert proposed("Where is the", " courtyard today?") == ""
    assert proposed("Where is the", " courtyard today?", strict=False) == "Where is the courtyard"
    assert proposed("Where is the", " courtyard") == ""
    assert proposed("Where is the", " 10?") == ""
    assert proposed("Where is the", "?") == ""
    assert not proposed("Hello", " there!")


def test_hidden_inputs_are_separate():
    row = example()
    inputs = schedule([row])
    first_note, text = inputs[key(row.notes, "Where is the")]
    assert "courtyard" not in prompt(first_note, text)
    row.target = "Something else"
    assert schedule([row]) == inputs
    assert next(bounds(example()))["eligible_one_more"] == 1


def test_a_word_has_to_arrive_earlier():
    row = example()
    result = estimate(row, response(row, " courtyard?"))
    assert result["estimated_ms"] == -550 and result["gained_ms"] == 460
    for delta, delay in ((" Courtyard?", 50), (" courtyard?", 511), (" yard?", 50), ("court?", 50)):
        result = estimate(row, response(row, delta, delay))
        assert result["estimated_ms"] == -90 and result["earlier75"] == 0


def test_split_discards_earnings_but_not_the_budget():
    row = example()
    row.stream[:0] = [
        Offer(-1300, "primary", "Where is the?"),
        Offer(-1100, "end", "Where is the?"),
        Offer(-800, "split", "Where is the"),
    ]
    one = estimate(row, response(row, " courtyard?"))
    assert one["estimated_ms"] == -90 and one["started"] == 1
    two = estimate(row, response(row, " courtyard?"), capacity=2)
    assert two["estimated_ms"] == -550 and two["started"] == 2


def test_supersession_and_missing_lookahead():
    row = example()
    row.stream.insert(1, Offer(-575, "primary", "Where is the new?"))
    result = estimate(row, response(row, " courtyard?"))
    assert result["gained_ms"] == 0 and result["superseded"] == 1 and result["overlap"] == 1
