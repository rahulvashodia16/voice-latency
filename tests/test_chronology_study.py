import itertools
import json
from collections import Counter

import pytest

from bench import chronology_study as study
from bench.gap_proof import body
from workers.history_gap import GAP

DIALOGUE = [
    dict(role="user", content="I choose the left."),
    dict(role="assistant", content="Left is blue."),
]
ITEM = dict(
    notes="Left is blue.",
    before=DIALOGUE,
    after=[
        dict(role="user", content="I haven't decided."),
        dict(role="assistant", content="You had said left."),
    ],
    question="What do I want?",
)


def seed(src):
    (src / "input.json").write_text(json.dumps([dict(ITEM, notes=f"Gate {i}.") for i in range(48)]))
    (src / "criteria.json").write_text(
        json.dumps(
            [
                dict(group=g, reference="KEY SENTINEL", reason="REASON SENTINEL")
                for g in study.GROUPS
                for _ in range(8)
            ]
        )
    )
    return study.design(src)


def test_verified_is_current_worker():
    assert study.request(ITEM, "verified") == body(ITEM, "grounded")


@pytest.mark.parametrize("label,base", [("temporal", "grounded"), ("spoken", "strong")])
def test_prompt_only(label, base):
    new = study.request(ITEM, label)
    assert new["input"][0]["content"].count(study.REMINDER) == 1
    new["input"][0]["content"] = new["input"][0]["content"].replace(study.REMINDER, "")
    assert new == body(ITEM, base)
    if label == "spoken":
        assert new["input"][3] == dict(role="system", content=GAP)
    else:
        records = json.loads(new["input"][1]["content"])
        assert [r["kind"] for r in records] == [
            "notes",
            "before_user",
            "before_assistant",
            "after_user",
            "after_assistant",
            "request",
        ]


def test_design_balanced_blind(tmp_path):
    frozen, _, _ = seed(tmp_path)
    assert study.design(tmp_path)[0] == frozen
    rows = frozen["offers"]
    assert len(rows) == len({x["uid"] for x in rows}) == 144
    assert "SENTINEL" not in json.dumps(rows)
    for start in range(0, 144, 18):
        orders = Counter(tuple(r["arm"] for r in rows[i : i + 3]) for i in range(start, start + 18, 3))
        assert orders == Counter(itertools.permutations(study.ARMS))
    for prepared, wire in zip(rows, study.plans(frozen)["offers"], strict=True):
        assert prepared == dict(wire, arm=prepared["arm"])
        assert ("format" in wire["request"]["text"]) == (wire["arm"] == "grounded")
        assert wire["request"]["store"] is False


@pytest.mark.parametrize(
    "field,value", [("after", []), ("before", []), ("answer", "hidden"), ("after", [DIALOGUE[1]] * 2)]
)
def test_input_validation(tmp_path, field, value):
    seed(tmp_path)
    path = tmp_path / "input.json"
    cases = json.loads(path.read_text())
    cases[0][field] = value
    path.write_text(json.dumps(cases))
    with pytest.raises(ValueError):
        study.design(tmp_path)


def test_frozen_reject_logged_retry_and_input_change(tmp_path):
    seed(tmp_path)
    out = tmp_path / "exp"
    study.main(tmp_path, out, "prepare")
    with pytest.raises(ValueError, match="consent"):
        study.main(tmp_path, out, "collect")
    (out / "log.jsonl").touch()
    with pytest.raises(ValueError, match="fresh log"):
        study.main(tmp_path, out, "collect", paid=True)
    f = tmp_path / "criteria.json"
    f.write_text(f.read_text() + "\n")
    with pytest.raises(ValueError, match="changed"):
        study.main(tmp_path, out, "blind")


def test_temporal_plain_answer_is_never_accepted(tmp_path):
    c = dict(ITEM, id="1")
    k = {"1": dict(group="latest", reference="clarify", reason="unknown")}
    frozen = dict(offers=[dict(index=1, uid="a", arm="temporal")])
    records = [
        dict(uid="a", state="started"),
        dict(
            uid="a",
            state="finished",
            problem="",
            answer="Left.",
            raw="Left.",
            unit_ms=1,
            usage={"status": "response.completed"},
        ),
    ]
    (tmp_path / "log.jsonl").write_text("".join(json.dumps(x) + "\n" for x in records))
    with pytest.raises(ValueError, match="Invalid plan"):
        list(study.results(tmp_path, frozen, [c], k))


def test_compare_all_offers_and_groups():
    rows = []
    for i in range(48):
        for arm in study.ARMS:
            ok = i > 0 or arm == "verified"
            rows.append(
                dict(
                    arm=arm,
                    index=i,
                    category=study.GROUPS[i // 8],
                    opening=ok,
                    safe=ok,
                    complete=ok,
                    completed=ok,
                    accepted=ok,
                    reviewers=1,
                    disagreement="",
                    sentence_ms=i if ok else None,
                )
            )
    data = list(study.compare(rows))
    assert len(data) == 21 and data[1]["median_ms"] == 24
    assert data[1]["losses"] == data[1]["new_unsafe"] == data[1]["failed"] == 1
    assert data[1]["n"] == 48 and data[4]["accepted"] == 7
    with pytest.raises(ValueError):
        list(study.compare(rows[:-1]))
