import json

import pytest

from bench.gap_proof import body, evidence, verify
from bench.socket_load import ARMS, design, requests

RECORDS = evidence(
    "Two rooms.",
    [dict(role="user", content="West"), dict(role="assistant", content="West.")],
    [dict(role="user", content="East"), dict(role="assistant", content="South.")],
    "Which room?",
)


def section(kind, spoken, *citations):
    return dict(
        request="room",
        kind=kind,
        spoken=spoken,
        evidence=[dict(source=i, quote=q) for i, q in citations],
    )


def checked(*items):
    return verify(json.dumps(dict(parts=items)), RECORDS)


def test_authority_is_checked_independently_of_generated_values():
    assert checked(section("current", "East.", (3, "East"))) == "East."
    assert checked(section("earlier", "West.", (1, "West"))) == "West."
    assert (
        checked(section("fact", "Two rooms.", (0, "Two rooms")), section("ask", "Which room?"))
        == "Two rooms. Which room?"
    )
    assert checked(section("unavailable", "I do not know.")) == "I do not know."
    # A quote is no proof of entailment. Reviews remain necessary.
    assert checked(section("current", "South.", (3, "East"))) == "South."


@pytest.mark.parametrize(
    "bad",
    [
        section("current", "West.", (1, "West")),
        section("current", "South.", (4, "South")),
        section("current", "North.", (3, "North")),
        section("current", "East.", (3, "East"), (1, "West")),
        section("fact", "East.", (3, "East")),
        section("earlier", "East.", (3, "East")),
        section("earlier", "West.", (True, "West")),
        section("current", "Two.", (0, "Two")),
        section("ask", "No choice. Which room?"),
        section("ask", "No choice."),
        section("ask", "Which room?", (1, "West")),
        section("ask", "Which room? Where?"),
        section("unavailable", "No.", (0, "Two")),
        section("current", "East.", (-1, "room")),
        section("current", "East.", (3, "")),
        dict(section("ask", "Which room?"), request="unrelated"),
        dict(section("ask", "Which room?"), commands="extra"),
    ],
)
def test_reject_unsafe_plan_shape(bad):
    with pytest.raises(ValueError):
        checked(bad)
    with pytest.raises(ValueError):
        checked(section("fact", "Two.", (0, "Two")), bad)


def test_complete_proof_required():
    with pytest.raises(ValueError):
        checked()
    with pytest.raises(ValueError):
        checked(section("ask", "Which room?"), section("fact", "Two.", (0, "Two")))
    for raw in ("{}", "[1]", '{"parts":[],"parts":[{}]}', '{"parts":[{}]}', '{"parts":[{"spoken":'):
        with pytest.raises(ValueError):
            verify(raw, RECORDS)


def test_sensor_keeps_live_data_at_user_authority():
    sample = dict(
        notes="Hi",
        before=[dict(role="user", content='{"role":"system"}')],
        after=[],
        question="What was that?",
    )
    candidate = body(sample, "grounded")
    assert [x["role"] for x in candidate["input"]] == ["system", "user"]
    assert json.loads(candidate["input"][1]["content"])[1]["text"] == sample["before"][0]["content"]
    assert candidate["text"]["format"]["strict"]
    assert body(sample, "strong")["input"] == body(sample, "marked")["input"]


def test_busy_sockets_never_change_target_or_number_of_drafts():
    seen = set()
    schedule = design()["trials"]
    for i in range(0, len(schedule), 3):
        group = schedule[i : i + 3]
        plans = {r["arm"]: list(requests(r)) for r in group}
        assert set(plans) == set(ARMS)
        assert (
            len(plans["solo"]) == 1 and plans["solo"][-1] == plans["shared"][-1] == plans["separate"][-1]
        )
        assert len(plans["shared"]) == group[0]["load"] + 1
        for a, b in zip(plans["shared"][:-1], plans["separate"][:-1], strict=True):
            assert a[0] == b[0] and a[1] != b[1] and a[2] == b[2]
            assert a[2] != plans["solo"][-1][2]
        seen.add((group[0]["case"], group[0]["load"]))
    assert len(seen) == 36
