import json

import numpy as np
import soundfile as sf

from bench.export import turns
from bench.extension import schedule
from bench.fixtures import FIXTURES
from bench.run import digest, trial_list
from workers.anticipate import hours_question


def test_inputs_are_disjoint_labeled_and_sound():
    index = json.loads((FIXTURES / "index.json").read_text())
    dev = {r["clip_id"] for r in trial_list("screen")}
    final = {
        r["clip_id"] for r in trial_list("confirm", {"conditions": {"livekit": "A", "pipecat": "A"}})
    }
    assert not dev.intersection(final) and dev.union(final) == set(index)
    assert len(dev) == 12 and len(final) == 24
    for k, v in index.items():
        path = FIXTURES / (k + ".wav")
        pcm, sr = sf.read(path)
        assert sr == v["rate"] == 48000 and digest(path) == v["sha256"]
        assert 0 < v["start"] < v["end"] < len(pcm)
        assert np.std(pcm[v["start"] : v["end"]]) > 0.015
        if v["gap_ms"]:
            start = v["gap_start"]
            assert not np.any(pcm[start : start + v["gap_ms"] * 48])


def test_optimization_has_equal_controls_and_challenges():
    inputs = json.loads((FIXTURES / "extra.json").read_text())
    rows = schedule("predict")
    assert len(rows) == 48 and len(schedule("preempt")) == 24
    for r in rows:
        info = inputs[r["clip_id"]]
        assert bool(hours_question(info["text"])) == (r["category"] == "hours")
        assert {
            x["condition"] for x in rows if x["worker"] == r["worker"] and x["pair_id"] == r["pair_id"]
        } == {"N", "F"}


def test_manual_endpoint_controls_and_new_prompts():
    rows = schedule("endpoint")
    fresh = schedule("validation")
    assert len(rows) == 48 and len(fresh) == 24
    assert not {r["clip_id"] for r in fresh} & {r["clip_id"] for r in rows}
    assert {r["condition"] for r in fresh} == {"G"}
    inputs = json.loads((FIXTURES / "extra.json").read_text())
    for r in fresh:
        item = inputs[r["clip_id"]]
        assert digest(FIXTURES / (r["clip_id"] + ".wav")) == item["sha256"]
        assert bool(hours_question(item["text"])) == (r["category"] == "hours")


def test_turns_report_cancelled_and_missing_attempts():
    assert list(turns({}, [], "error"))[0]["trial_status"] == "error"
    a, b = turns(
        dict(trial_id="trial"),
        [
            dict(event="proposal", turn_id=1),
            dict(event="cancelled", turn_id=1),
            dict(event="raw_final", turn_id=2, text="When do you open today?"),
            dict(event="final", turn_id=2, text="canonical question"),
            dict(event="answer", turn_id=2, text="Nine."),
        ],
        "ok",
    )
    assert a["cancellations"] == 1 and not a["answer"]
    assert b["transcript"] == "When do you open today?" and b["answer"] == "Nine."
