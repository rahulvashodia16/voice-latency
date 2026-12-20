import pytest

from workers.turn_policy import Planner, identity
from workers.worded import Worded, private_request


@pytest.mark.parametrize(("text", "key"), [
    ("May I borrow 29 dictionaries?", "May I borrow twenty nine dictionaries"),
    ("0, 17", None),
    ("Keep 105 and return 84.", "Keep one hundred five and return eighty four"),
    ("92 miles. 9 smiles.", "Ninety two miles. Nine smiles"),
    ("Use 5 chairs, actually use 19!", "Use five chairs, actually use nineteen"),
    ("No one is there.", None),
])
def test_general_cardinal_format(text, key):
    assert private_request(text) == key


@pytest.mark.parametrize("value", [
    "-12", "+43", "−3", "$34", "- 7", "2.35", "16:30", "35%", "4b", "001", "4/5", "1,234",
    "8th", "2³", "5–6", "2 8", "10-12", "1,2", "4+7", "١", "४", "1305",
])
def test_decline_non_cardinal(value):
    assert not private_request("Please keep " + value + " in mind.")


def test_raw_local_and_primary_words_and_voice_agreement_stay_separate():
    planner = Worded(coordinate=True)
    text = "Where did the 42 birds fly?"
    request = "Where did the forty two birds fly"
    assert planner.observe(text, "local", 1) == (request, False)
    assert planner.spent == 1 and planner.latest == {"local": identity(text)}
    assert planner.started == {request: 1}
    assert not planner.audible_candidate(request, quiet=160)
    assert planner.final(text) == identity(text)
    assert planner.final("Where did the four birds fly?") != request
    assert not planner.observe(text, "local", 1.6)
    assert planner.spent == 1 and planner.started == {request: 1}
    assert not planner.audible_candidate(request, quiet=160)
    assert planner.observe(request + "?", "primary", 1.8, eager=True) == (request, True)
    assert planner.spent == 1
    assert planner.audible_candidate(request)
    assert planner.final(request) == request


def test_a_refused_or_resumed_guess_cannot_certify_speech():
    p = Worded(coordinate=True)
    initial = "Where do the 27 boats stop?"
    key, _ = p.observe(initial, "local", 1)
    p.refused(key)
    assert p.spent == 0 and not p.started
    assert p.observe(initial, "local", 1.1) == (key, False)
    p.resume()
    assert not p.audible_candidate(key, quiet=160) and p.latest == {}
    p.resume(split=True)
    assert not p.started and p.spent == 1


def test_only_rewrite_private_new_admissions():
    text = "Can I buy 23 horses?"
    a, b = Worded(coordinate=True), Planner(coordinate=True)
    for i, (source, transcript) in enumerate([
        ("primary", text), ("local", text), ("local", "Can I buy horses?"),
        ("primary", "Can I buy twenty three horses?"),
    ]):
        assert a.observe(transcript, source, i, eager=True) == b.observe(transcript, source, i, eager=True)
        assert a.spent == b.spent and a.latest == b.latest
        assert a.final(transcript) == b.final(transcript)

