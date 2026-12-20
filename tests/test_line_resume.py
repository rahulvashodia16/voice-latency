"""Completed jobs, including failed offers, are never resubmitted."""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from bench import line_resume as recover
from bench.trial import sha


def recorded(jobs):
    return [
        dict(
            j,
            state=state,
            **({"events": [], "connections": [], "failure": "test"} if state == "terminal" else {}),
        )
        for state in ("started", "terminal")
        for j in jobs
    ]


def test_require_complete_matched_prefix():
    order = [dict(id=n) for n in range(4)]
    prior = recorded(order[:2])
    assert recover.completed(prior, order, 2) == 2
    for bad in [[], prior[:2], prior[1:], prior[::-1], prior * 2, prior * 3, [*prior, prior[-1]]]:
        with pytest.raises(ValueError):
            recover.completed(bad, order, 2)


@pytest.mark.asyncio
async def test_appends_unseen_only(tmp_path, monkeypatch):
    origin = recover.line_recognition
    root, out = tmp_path / "source", tmp_path / "run"
    root.mkdir()
    out.mkdir()
    (root / "input.json").write_text("{}")
    inputs = {uid: {"wide": b"w", "phone": b"p"} for uid in ("a", "b")}
    monkeypatch.setattr(origin, "waveforms", lambda source: inputs.items())
    order = list(origin.schedule(inputs, 123, origin.MODES[:2]))
    plan = dict(
        order=order,
        seed=123,
        regional_only=True,
        driver=sha(Path(origin.__file__)),
        stream=sha(Path(recover.context_probe.__file__)),
        manifest=sha(root / "input.json"),
    )
    (out / "plan.json").write_text(json.dumps(plan))
    log = out / "records.jsonl"
    prefix = "".join(json.dumps(row) + "\n" for row in recorded(order[:2]))
    log.write_text(prefix)
    issued = []

    async def attempt(client, meter, job, pcm):
        issued.append(job)
        return dict(job, events=[], connections=[])

    monkeypatch.setattr(origin, "try_one", attempt)
    monkeypatch.setattr(recover, "CloudMeter", MagicMock())
    await recover.resume(root, out, False)
    assert issued == [] and log.read_text() == prefix
    await recover.resume(root, out, True)
    assert issued == order[2:] and log.read_text().startswith(prefix)
    saved = log.read_bytes()
    await recover.resume(root, out, True)
    assert issued == order[2:] and log.read_bytes() == saved
    (root / "input.json").write_text("changed")
    with pytest.raises(ValueError):
        await recover.resume(root, out, True)
