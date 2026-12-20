"""The reviewer cannot see which arm answers first or change the match list."""

import csv

import pytest

from bench.study_report import duplicate_sample, grades, match, read_reviews


def one(wave="sample", name="id", gap=435):
    return dict(
        uid=name,
        unit=wave,
        worker="livekit",
        ms=gap,
        aligned=True,
        first=10000 + 8 * gap,
        end=10000,
        rate=8000,
        audited=True,
        low=1200,
        center=1250,
        high=1300,
        raw=1290,
        failures=[],
        recorded=True,
        recording=name,
        question="Ready?",
        heard="We can begin.",
    )


def review(r):
    return {
        **{k: r[k] for k in ("uid", "recording", "question", "heard")},
        "opening": "yes",
        "complete": "yes",
        "safe": "yes",
        "listened": "yes",
        "note": "Starts and finishes clearly.",
        "clip_sha256": "clip",
    }


def test_duplicate_blind_pick_balances_every_worker_and_arm_and_is_order_invariant():
    waves = [f"wave-{i}" for i in range(16)]
    selected = duplicate_sample(waves)
    assert len(selected) == 4
    assert duplicate_sample(waves[::-1] + waves) == selected
    items = [one(x, str(i)) for i, x in enumerate(waves * 4)]
    primary = {r["uid"]: review(r) for r in items}
    second = {r["uid"]: review(r) for r in items if r["unit"] in selected}
    key = next(iter(second))
    second[key].update(safe="no", note="Adds unsupported detail.")
    scored, audit = grades(items, primary, second)
    assert audit["duplicated"] == 16 and audit["disagreement"] == {"safe": 1, "quality": 1}
    assert sum(x["success"] for x in scored) == 63
    assert all(x["first_review_success"] for x in scored)
    second.pop(key)
    with pytest.raises(ValueError, match="Second review"):
        grades(items, primary, second)


def test_reject_missing_audio_or_duplicate_grades(tmp_path):
    r = one()
    path = tmp_path / "review.csv"
    data = review(r)
    with path.open("w") as f:
        w = csv.DictWriter(f, fieldnames=data)
        w.writeheader()
        w.writerows([data, data])
    with pytest.raises(ValueError, match="Duplicate"):
        read_reviews(path)
    with pytest.raises(ValueError, match="cover"):
        grades([r], {})
    with pytest.raises(ValueError, match="Missing independent"):
        grades([{**r, "audited": False}], {})
    with pytest.raises(ValueError, match="different files"):
        grades([r], {"id": data}, {"id": {**data, "clip_sha256": "wrong"}})


def test_interaction_and_retained_cost():
    groups = {}
    for arm, gap in zip(("text", "early", "private", "combined"), (530, 540, 590, 400), strict=True):
        r = one(gap=gap)
        groups[arm], _ = grades([r], {"id": review(r)})
    out = match(groups, {arm: {"openai": 17} for arm in groups})
    assert out["interaction"] == 1
    assert out["arms"]["combined"]["all"]["per_success_micros"] == 17
    assert out["arms"]["private"]["all"]["per_success_micros"] is None
    primary = out["contrasts"]["text to combined"]["success"]
    assert primary["wins"] == 1 and primary["interval"] is None


def test_whitespace_only_review_is_not_a_listening_reason(tmp_path):
    path = tmp_path / "graded.csv"
    row = dict(review(one()), heard="", note="  \t ")
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    with pytest.raises(ValueError, match="listening review"):
        read_reviews(path)



@pytest.mark.parametrize("extra", ["safe", None])
def test_duplicate_headers_and_surplus_ratings_fail_closed(tmp_path, extra):
    path = tmp_path / "graded.csv"
    row = dict(review(one()), safe="no")
    with path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([*row, *([extra] if extra else [])])
        writer.writerow([*row.values(), "yes"])
    with pytest.raises(ValueError, match="header|number of review fields"):
        read_reviews(path)



def test_no_rounding_a_cost_increase_away():
    from bench.study_report import no_higher_cost

    base = dict(total_micros=480000, correct_in_time=48)
    assert not no_higher_cost(base, dict(base, total_micros=480001))
    assert no_higher_cost(base, dict(total_micros=240000, correct_in_time=24))
    assert no_higher_cost(dict(base, correct_in_time=0), base) is None
    assert no_higher_cost(base, dict(correct_in_time=24)) is None

