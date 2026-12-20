import copy
import json
from collections import Counter

import numpy as np
import pytest

from bench import worded_study as w


def requests():
    return [
        dict(id=i + 1, family=group, text=f"Example question {i}?")
        for i, group in enumerate(k for k in w.FAMILIES for _ in range(8))
    ]


def labels():
    return [dict(id=i + 1, reference=f"private grading criterion {i}") for i in range(32)]


def test_each_voice_occurs_twice_in_every_category():
    raw = w.voices()
    assert raw == w.voices()
    assert all(Counter(raw[i:i + 8]) == Counter(list(w.VOICES) * 2) for i in range(0, 32, 8))


@pytest.mark.parametrize("damage", ["key", "notes", "same", "wrong", "id", "group", "extra", "empty"])
def test_corrupt_writer_inputs(damage):
    data, answers = requests(), labels()
    if damage == "key":
        answers.pop()
    if damage == "notes":
        data[3]["notes"] = "extra"
    if damage == "same":
        data[0]["text"] = data[-1]["text"]
    if damage == "wrong":
        answers[0]["id"] = True
    if damage == "id":
        data[0]["id"] = 0
    if damage == "group":
        data[3]["family"] = "other"
    if damage == "extra":
        answers[0]["question"] = "extra"
    if damage == "empty":
        answers[0]["reference"] = " "
    with pytest.raises(ValueError):
        w.inspect_requests(data)
        w.inspect_keys(answers)


def test_render_never_reads_a_key_and_hashes_the_actual_waves(tmp_path, monkeypatch):
    data, keys = requests(), labels()
    folder = tmp_path / "speech"
    rng = np.random.default_rng(61)
    offered = []

    def speak(text, voice):
        offered.append((text, voice))
        return rng.normal(0, 0.1, 6400).astype(np.float32)

    monkeypatch.setattr(w.challenges, "speak", speak)
    w.render(folder, data)
    assert offered == list(zip((item["text"] for item in data), w.voices(), strict=True))
    raw = (folder / "input.json").read_text()
    assert "private grading" not in raw and "family" not in raw
    refs = json.loads(w.bind(folder, data, keys))
    assert len(refs["clips"]) == 32
    for row, key in zip(refs["clips"], keys, strict=True):
        assert row["reference"] == key["reference"]
        assert row["sha256"] == w.trial.sha(folder / row["file"])
    (folder / "01.flac").write_bytes((folder / "02.flac").read_bytes())
    with pytest.raises(ValueError):
        w.bind(folder, data, keys)


def plans():
    settings = dict(strategy="assisted", eagerness="high", pcm=True, isolated_input=True, separate=True,
                    sip=False, answer_profile="luna-default", preview_asr="v2-retry",
                    native_end=False, text_only=False, confirmed_only=False, max_drafts=None)
    files = {f".local/models/parakeet-v2/{k}": v for k, v in w.VERSIONS["v2"][1].items()}
    files["workers/worded.py"] = "fake"
    base = dict(manifest="fake", sources=files, samples={str(n): n for n in range(32)},
                calls={f"{worker}-{i:02d}": [i] for worker in ["livekit", "pipecat"] for i in range(1, 33)},
                settings=settings)
    other = copy.deepcopy(base)
    other["settings"]["worded"] = True
    return dict(combined=base, worded=other)


@pytest.mark.parametrize("case", ["ok", "also", "no", "input", "model", "extra", "voice", "trigger", "missing"])
def test_only_one_setting_can_differ(case):
    data = plans()
    alt, control = data["worded"], data["combined"]
    if case == "ok":
        w.validate(data)
        return
    if case == "also":
        control["settings"]["worded"] = True
    if case == "no":
        alt["settings"]["worded"] = False
    if case == "input":
        alt["manifest"] = "bad"
    if case == "model":
        for arm in data.values():
            del arm["sources"][".local/models/parakeet-v2/tokens.txt"]
    if case == "extra":
        data["unknown"] = alt
    if case == "voice":
        for arm in data.values():
            arm["settings"]["strategy"] = "local-voice"
    if case == "trigger":
        alt["settings"]["native_end"] = True
    if case == "missing":
        for arm in data.values():
            del arm["calls"]["pipecat-22"]
    with pytest.raises(ValueError):
        w.validate(data)


@pytest.mark.parametrize("change", ["ok", "unsupported", "control", "different", "disputed", "abandoned", "clip"])
def test_primary_identity_and_final_evidence(monkeypatch, change):
    monkeypatch.setattr(w.transfer_trial, "observed", lambda *_: None)
    target = "How far is seven miles"
    trace = [
        dict(event="private_spelling", observed="How far is 7 miles?", request=target),
        dict(event="spelling_selected", request=target, has_token=True),
        dict(event="selection", text=target + "?", hint=False),
        dict(event="final", text=target + "?"),
    ]
    row = dict(events=trace, variant=dict(implementation={"worded.py": "ok"}), notes="")
    arm = "combined" if change == "control" else "worded"
    if change == "ok":
        w.verify_runtime(row, plans()[arm])
        result = {}
        w.describe(result, row)
        assert result["spelling_final"] and result["text_started"] == 1
        return
    if change == "unsupported":
        trace[0]["observed"] = "How far is 9 miles?"
    if change == "different":
        trace[2]["text"] = "How far is eight miles?"
    if change == "disputed":
        trace[2]["hint"] = True
    if change == "abandoned":
        trace.insert(1, dict(event="endpoint_abandoned"))
    if change == "clip":
        row["notes"] = "extra"
    with pytest.raises(ValueError):
        w.verify_runtime(row, plans()[arm])

