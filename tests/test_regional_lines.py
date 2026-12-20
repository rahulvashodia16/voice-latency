"""Offline references cannot enter the driver or match a different recording."""

import json

import numpy as np
import pytest
import soundfile as sf

from bench.line_recognition import MODES, schedule, waveforms
from bench.line_report import contrasts, read
from bench.protected_report import paired
from bench.trial import sha


def save(path, data):
    path.write_text(json.dumps(data))


def log(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_regional_pair_and_hidden_labels(tmp_path):
    source, labels, lines, window = (tmp_path / d for d in ["source", "labels", "lines", "window"])
    for path in (source, labels, lines, window):
        path.mkdir()
    wav = source / "test.wav"
    sf.write(wav, np.sin(np.arange(16000) * 0.1) * 0.25, 16000)
    turn = dict(file=wav.name, sha256=sha(wav), text="", end_ms=998)
    save(source / "input.json", dict(turns=[turn]))
    ref = dict(turn, text="I saw four trees.")
    save(labels / "input.json", dict(turns=[ref]))
    save(labels / "families.json", [dict(file=wav.name, family="small")])
    manifest = sha(source / "input.json")
    inputs = dict(waveforms(source))
    jobs = list(schedule(inputs, 3, MODES[:2]))
    assert len(jobs) == 2 and {j["kind"] for j in jobs} == {"wide", "phone"}
    assert all("text" not in job and job["region"] == "in" for job in jobs)
    save(lines / "plan.json", dict(seed=3, order=jobs, regional_only=True, manifest=manifest))
    events = [dict(kind="EndOfTurn", text="I saw five trees.", ms=1800)]
    log(
        lines / "records.jsonl",
        [dict(j, state=s, events=events, connections=[]) for s in ("started", "terminal") for j in jobs],
    )
    rows = list(read(source, lines, labels))
    assert len(rows) == 2 and {r["reference"] for r in rows} == {ref["text"]}
    assert len(list(contrasts(rows))) == 3
    samples = [
        dict(
            source="masked",
            turn=1,
            sha256=j["pcm"],
            codec="linear" if j["kind"] == "wide" else "PCMU",
            reference="",
        )
        for j in jobs
    ]
    save(window / "plan.json", dict(inputs={"masked": manifest}, models=["A"], samples=samples))
    log(window / "results.jsonl", [dict(s, model="A", text="I saw six trees.") for s in samples])
    with pytest.raises(ValueError, match="Missing offline"):
        list(paired(lines, window))
    pairs = list(paired(lines, window, labels=labels / "input.json"))
    assert [s["reference"] for _, s in pairs] == [ref["text"]] * 2
    save(labels / "input.json", dict(turns=[dict(ref, sha256="unrelated")]))
    with pytest.raises(ValueError, match="Mismatched"):
        list(read(source, lines, labels))
    with pytest.raises(ValueError, match="Mismatched"):
        list(paired(lines, window, labels=labels / "input.json"))
    save(lines / "plan.json", dict(seed=3, order=jobs, manifest=manifest))
    with pytest.raises(ValueError, match="Changed order"):
        list(read(source, lines))
