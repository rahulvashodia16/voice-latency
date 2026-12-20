import itertools
import json
from collections import Counter
from types import SimpleNamespace

import pytest

from bench.text_panels import distribute
from bench.text_transfer import GROUPS, MARKERS, main, plan, sequence


def case(i):
    return dict(
        id=f"private-id-{i}",
        notes="Known information",
        before=[
            {"role": "user", "content": "An old preference."},
            {"role": "assistant", "content": "The earlier answer."},
        ],
        after=[],
        question=f"What is the choice, question {i}?",
    )


def inputs(src):
    src.mkdir()
    cases = [case(i) for i in range(48)]
    labels = [
        dict(id=c["id"], group=GROUPS[i % 6], reference=f"Private rubric {i}")
        for i, c in enumerate(cases)
    ]
    (src / "input.json").write_text(json.dumps(cases))
    (src / "rubric.json").write_text(json.dumps(labels))


def test_order_content_and_blinding(tmp_path):
    inputs(tmp_path / "source")
    frozen = plan(tmp_path / "source")
    offers = frozen["offers"]
    assert len(offers) == len({r["uid"] for r in offers}) == 144
    assert "Private rubric" not in str(offers) and "private-id-" not in str(offers)
    for b in range(0, 144, 18):
        orders = []
        for i in range(b, b + 18, 3):
            block = offers[i : i + 3]
            orders.append(tuple(o["arm"] for o in block))
            assert len({o["index"] for o in block}) == 1
            for o in block:
                assert o["history"][:2] == case(o["index"] - 1)["before"]
                assert len(o["history"]) == (2 if o["arm"] == "original" else 3)
                if o["arm"] != "original":
                    assert o["history"][2] == dict(role="system", content=MARKERS[o["arm"]])
        assert set(orders) == set(itertools.permutations(MARKERS))
    mapped = distribute(
        [
            dict(
                **o,
                question=o["text"],
                recognized=o["text"],
                required="grade",
                forbidden="",
                answer="reply",
                completed=True,
            )
            for o in offers
        ]
    )
    counts = Counter()
    for group in mapped.values():
        for visible, uid in group:
            assert not {"category", "arm", "uid", "index", "first_ms"}.intersection(visible)
            counts[uid] += 1
    assert Counter(counts.values()) == {1: 108, 2: 36}


@pytest.mark.parametrize("change", ["diagnostics", "role", "unpaired", "empty", "duplicate"])
def test_malformed_history_never_reaches_provider(change):
    c = case(1)
    c["after"] = case(2)["before"]
    if change == "diagnostics":
        c["reference"] = "unavailable to worker"
    elif change == "role":
        c["after"][0]["role"] = "system"
    elif change == "unpaired":
        c["after"].pop()
    elif change == "empty":
        c["before"] = []
    with pytest.raises(ValueError):
        list(sequence([c, case(1)] if change == "duplicate" else [c]))


def test_mutation_after_freeze_is_detected(tmp_path):
    src = tmp_path / "src"
    inputs(src)
    config = SimpleNamespace(study="gap", action="plan", src=src, folder=tmp_path / "output")
    main(config)
    config.action = "collect"
    with (src / "input.json").open("a") as file:
        file.write(" ")
    with pytest.raises(ValueError, match="Changed design"):
        main(config)


def test_compact_answers_keep_identical_requests_and_balanced_order(tmp_path):
    from bench.text_transfer import COMPACT_GROUPS
    from workers.answer import POLICY

    cases = [
        dict(id=f"record-{i}", notes="", history=[], question=f"Could you answer question {i}?")
        for i in range(48)
    ]
    rubric = [
        dict(id=c["id"], reference="Private grading", group=COMPACT_GROUPS[i % 6])
        for i, c in enumerate(cases)
    ]
    (tmp_path / "input.json").write_text(json.dumps(cases))
    (tmp_path / "rubric.json").write_text(json.dumps(rubric))
    design = plan(tmp_path, "concise")
    assert len(design["offers"]) == 96
    assert design["policies"]["ordinary"] == POLICY
    assert design["policies"]["concise"].startswith(POLICY)
    assert "Private grading" not in str(design)
    for x in range(0, 96, 4):
        a, b, c, d = design["offers"][x : x + 4]
        assert a["arm"] == d["arm"] and a["arm"] != b["arm"] == c["arm"]
        for i, j in [(a, b), (c, d)]:
            assert i["history"] == j["history"] == []
            assert i["notes"] == j["notes"] == ""
            assert i["text"] == j["text"] and i["index"] == j["index"]
