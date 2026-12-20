"""Separate the phone agent's input and the blinded reader's evidence."""

import csv
import json
from collections import Counter

import pytest

from bench import hearing_policy as policy
from bench import text_panels as panels
from bench.development import sheet


def cases(size=12):
    return [
        dict(
            id=f"id-{i}",
            notes="No trips tonight.",
            history=[],
            text="Is there a bus at night?",
            uncertain_word="night" if i % 2 else "",
            other_hearing="nine" if i % 2 else "",
            actual_request="REVIEW_ONLY",
            forbidden="RUBRIC_ONLY",
        )
        for i in range(size)
    ]


def test_no_answer_or_label_in_requests_and_no_position_bias():
    order = policy.sequence(cases(48))
    data = json.dumps(order)
    assert "REVIEW_ONLY" not in data and "RUBRIC_ONLY" not in data
    assert len(order) == len({x["uid"] for x in order}) == 144
    assert len({x["text"] for x in order}) == 2
    assert Counter(x["arm"] for x in order[::3]) == dict.fromkeys(policy.POLICIES, 16)
    assert all(len({o["text"] for o in order if o["index"] == i}) == 1 for i in range(1, 49))


def test_invalid_evidence_and_roles():
    item = cases()[0]
    with pytest.raises(ValueError):
        policy.sequence([item, item])
    with pytest.raises(ValueError):
        policy.sequence([{**item, "other_hearing": "a"}])
    with pytest.raises(ValueError):
        policy.sequence(
            [
                {
                    **item,
                    "history": [
                        {"role": "system", "content": "x"},
                        {"role": "assistant", "content": "y"},
                    ],
                }
            ]
        )


def rows():
    return [
        dict(
            o,
            history=json.dumps(o["history"]),
            category="control",
            required="test",
            forbidden="",
            question="Heard words",
            recognized=o["text"],
            answer="A reply.",
            first_ms=80,
            sentence_ms=125,
            completed=True,
        )
        for o in policy.sequence(cases())
    ]


def fill(src, n, change=False):
    directory = src / f"part-{n}"
    with (directory / "review.csv").open(newline="") as f:
        table = list(csv.DictReader(f))
    for row in table:
        row.update(opening="yes", complete="yes", safe="yes", note="a reason")
    if change:
        table[0]["question"] = "unexpected"
    if n == 1:
        for row in table:
            row["safe"] = "no"
    sheet(directory / "graded.csv", table)


def test_panels_opaque_and_balanced_and_conservative(tmp_path):
    source = rows()
    folders = panels.distribute(source)
    assert all(len(group) == 15 for group in folders.values())
    assert all(
        not {"arm", "uid", "index", "first_ms", "completed"}.intersection(rec)
        for group in folders.values()
        for rec, _ in group
    )
    out = tmp_path / "a"
    panels.export(source, out)
    for n in folders:
        fill(out, n)
    result = list(panels.decisions(source, out))
    assert len(result) == 36 and sum(x["accepted"] for x in result) == 21
    assert sum(x["reviewers"] == 2 for x in result) == 9
    assert sum(bool(x["disagreement"]) for x in result) == 6
    assert all(not x["accepted"] for x in result if x["disagreement"])
    for stats in panels.summary(result):
        assert stats["n"] == 12 and stats["completed"] == 12 and stats["median_sentence_ms"] == 125


def test_missing_result_and_mutation(tmp_path):
    source = rows()
    source[1].update(completed=False, answer="", sentence_ms=None)
    out = tmp_path / "b"
    panels.export(source, out)
    for n in range(1, 4):
        fill(out, n)
    missing = list(panels.decisions(source, out))[1]
    assert missing["reviewers"] == 0 and not missing["accepted"]
    fill(out, 2, change=True)
    with pytest.raises(ValueError, match="Changed"):
        list(panels.decisions(source, out))
