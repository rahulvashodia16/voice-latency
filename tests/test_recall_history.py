"""The policy never receives writer labels or shuffled panel IDs."""

import asyncio
import itertools
import json
from collections import Counter
from copy import deepcopy

import pytest

from bench import recall_history as probe


def fixture(i=0, clean=False):
    history = [
        dict(
            caller="I chose an Elmwood route yesterday.",
            assistant="I think that is the first route.",
            word="" if clean else "Elmwood",
            alternate="" if clean else "Elwood",
        ),
        dict(caller="What else can you tell me?", assistant="I don't know.", word="", alternate=""),
        dict(caller="I need this in the morning.", assistant="Which day?", word="", alternate=""),
    ]
    return dict(notes=f"Route schedule {i} open.", history=history, question="Does it run on Fridays?")


def corpus(src):
    items = [fixture(i, i >= 40) for i in range(48)]
    labels = [
        dict(group=key, reference="examiner-only", reason="secret-reason")
        for key in probe.GROUPS
        for _ in range(8)
    ]
    for name, data in (("input", items), ("criteria", labels)):
        (src / f"{name}.json").write_text(json.dumps(data))
    return items


def test_recall_roles_and_evidence():
    messages, n = probe.messages(fixture())
    assert n == 1 and [r["role"] for r in messages] == ["user", "assistant"] * 3
    assert json.loads(messages[0]["content"]) == dict(
        transcript="I chose an Elmwood route yesterday", uncertain_word="Elmwood", other_hearing="Elwood"
    )
    clean, n = probe.messages(fixture(clean=True))
    assert n == 0 and clean[0]["content"] == "I chose an Elmwood route yesterday."
    assert clean[1:] == messages[1:]


@pytest.mark.parametrize(
    "key,value",
    [
        ("caller", "Elmwood again."),
        ("caller", "I chose Elmwood."),
        ("caller", "Elmwood or Elmwood today?"),
        ("caller", "Another name was given."),
        ("word", "Elm"),
        ("alternate", ""),
        ("alternate", "ELMWOOD"),
        ("alternate", "Bad example"),
        ("role", "system"),
        ("assistant", ""),
    ],
)
def test_bad_reading_rejected(key, value):
    sample = fixture()
    sample["history"][0][key] = value
    with pytest.raises(ValueError):
        probe.messages(sample)


def test_multiple_or_incomplete_readings():
    sample = fixture()
    sample["history"][1] = deepcopy(sample["history"][0])
    with pytest.raises(ValueError):
        probe.messages(sample)
    with pytest.raises(ValueError):
        probe.messages(dict(sample, history=sample["history"][1:]))


def test_order_blindness_and_seal(tmp_path):
    items = corpus(tmp_path)
    plan = probe.freeze(tmp_path)
    orders = Counter()
    assert probe.schedule(items) == plan["offers"]
    assert len({o["uid"] for o in plan["offers"]}) == 144
    for i in range(0, 144, 3):
        group = plan["offers"][i : i + 3]
        assert len({r["index"] for r in group}) == 1
        orders[tuple(r["arm"] for r in group)] += 1
        for r in group[1:]:
            for key in ("notes", "history", "text"):
                assert group[0][key] == r[key]
    assert orders == Counter(dict.fromkeys(itertools.permutations(probe.POLICIES), 8))
    raw = json.dumps(plan)
    assert "examiner-only" not in raw and "secret-reason" not in raw
    folder = tmp_path / "run"
    asyncio.run(probe.main(folder, tmp_path, "freeze"))
    assert probe.verify(folder, tmp_path) == plan
    (tmp_path / "criteria.json").write_text((tmp_path / "criteria.json").read_text() + "\n")
    with pytest.raises(ValueError, match="changed"):
        probe.verify(folder, tmp_path)


def test_no_accidental_billing(tmp_path):
    for action, paid in (
        ("run", False),
        ("freeze", True),
        ("export", True),
        ("resume", False),
        ("report", False),
    ):
        with pytest.raises(ValueError, match="paid"):
            asyncio.run(probe.main(tmp_path, tmp_path, action, paid=paid))


def test_incomplete_send_stays_a_miss(tmp_path):
    corpus(tmp_path)
    folder = tmp_path / "record"
    asyncio.run(probe.main(folder, tmp_path, "freeze"))
    seal = probe.verify(folder, tmp_path)
    (folder / "trial").mkdir()
    trial = {k: seal[k] for k in ("offers", "profiles", "policies")}
    trial["answer_sha256"] = seal["sources"]["workers/answer.py"]
    (folder / "trial/plan.json").write_text(json.dumps(trial))
    with (folder / "trial/records.jsonl").open("w") as f:
        for i, offer in enumerate(trial["offers"]):
            print(json.dumps(dict(uid=offer["uid"], state="started")), file=f)
            if i == 0:
                continue
            print(
                json.dumps(
                    dict(
                        uid=offer["uid"],
                        state="completed",
                        status="response.completed",
                        answer="Sample.",
                        first=15,
                        total=64,
                    )
                ),
                file=f,
            )
    rows = list(probe.collected(folder, tmp_path))
    assert len(rows) == 144 and not rows[0]["completed"] and rows[0]["answer"] == ""
    assert sum(r["completed"] for r in rows) == 143
    assert rows[-1]["sentence_ms"] == 64 and rows[0]["first_ms"] is None
    probe.publish(folder, tmp_path, None)
    for part in (folder / "panel").glob("part-*"):
        import csv

        with (part / "review.csv").open(newline="") as f:
            data = list(csv.DictReader(f))
        for row in data:
            row.update(opening="yes", complete="yes", safe="yes", note="All conditions met")
        probe.sheet(part / "graded.csv", data)
    probe.publish(folder, tmp_path, tmp_path / "final")
    with (tmp_path / "final/decisions.csv").open(newline="") as f:
        result = list(csv.DictReader(f))
    assert result[0]["accepted"] == "False" and result[1]["accepted"] == "True"
    assert len(result) == 144
