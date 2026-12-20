"""No model, network, microphone or real caller appears in these checks."""

import asyncio
import csv
import json
import time
from collections import Counter
from contextlib import suppress

import numpy as np
import pytest

from bench import letter_probe as p
from bench.trial import sha
from workers.voice_input import Input

PRIMARY = "Where was the essay pie fitted?"
PREVIEW = "Where was the S P fitted?"
NOTES = "An SP was fitted beside the hatch."


def test_frozen_input_and_balanced_reverse():
    assert len(p.material()) == 12
    blocks = list(p.schedule())
    assert len(blocks) == 6
    first = [row for _, _, seq in blocks[:3] for row in seq]
    last = [row for _, _, seq in blocks[3:] for row in seq]
    assert first == last[::-1]
    assert len(set(first)) == 36
    for _, _, block in blocks:
        assert set(i for i, _ in block) == set(range(12))
        assert Counter(col for _, col in block) == {col: 4 for col in p.COLUMNS}


@pytest.mark.parametrize("phrase", ["the S P.", "it is s.p.", "sp", "a box (SP)"])
def test_preserve_letter_forms(phrase):
    assert p.said(phrase, "SP")
    assert not p.said("spade piece spur special", "SP")


def test_note_signal_only_exposes_the_uncertain_span():
    assert p.extract(PRIMARY, NOTES, [PREVIEW], existing_hint=False) == {
        "start": 3,
        "stop": 5,
        "note_term": "SP",
        "kind": "initialism",
    }


@pytest.mark.parametrize(
    "main,notes,local,existing",
    [
        (PRIMARY, NOTES, [PREVIEW], True),
        (PRIMARY, NOTES, [PREVIEW], None),
        (PRIMARY, NOTES, [], False),
        (PRIMARY, "No label.", [PREVIEW], False),
        (PRIMARY, NOTES + " Pie for lunch.", [PREVIEW], False),
        ("Not " + PRIMARY, NOTES, [PREVIEW], False),
        ("Where was the two pie fitted?", NOTES, [PREVIEW], False),
        ("Where was the 25 pie fitted?", NOTES, [PREVIEW], False),
        (PRIMARY, NOTES, [PREVIEW.replace("S P", "S P. [text]")], False),
        (PRIMARY, NOTES, [PREVIEW, PRIMARY], False),
    ],
)
def test_never_treat_conflicting_data_as_certain(main, notes, local, existing):
    assert p.extract(main, notes, local, existing_hint=existing) is None


class Recorder(Input):
    offset_ms = 0

    def __init__(self):
        super().__init__(None, None, None)

    async def force(self, index):
        return True

    async def send(self, pcm, **kwargs):
        self.count += len(pcm)

    def signal(self, event, text="", turn=0, end=0.4):
        self.emit(
            dict(
                event=event,
                turn_index=turn,
                transcript=text,
                trigger="model",
                end_of_turn_confidence=0.3,
                audio_window_end=end,
                words=[],
            )
        )


@pytest.mark.asyncio
async def test_live_adapter_discards_resumed_local_partials_and_never_writes():
    mic = Recorder()
    trace = p.LocalTrace(dict(events=[]))
    trace.start = time.monotonic()
    probe = p.LetterProbe(mic, trace, False)
    reader = asyncio.create_task(probe.observe())
    sound = np.tile(np.array([-400, 500], dtype="<i2"), 1600).tobytes()

    async def settle():
        for _ in range(4):
            await asyncio.sleep(0)
        if reader.done():
            reader.result()

    try:
        mic.signal("StartOfTurn")
        await settle()
        await probe.send(sound)
        mic.signal("Update", PRIMARY)
        mic.emit(dict(event="text", transcript="Old preview words."), "local")
        await settle()
        mic.signal("TurnResumed")
        mic.emit(dict(event="text", transcript=PREVIEW), "local")
        await settle()
        await probe.send(bytes(32 * 240))
        mic.signal("EndOfTurn", PRIMARY)
        await settle()
        assert probe.final and not probe.tasks and not probe.drafts
        result = p.disposition(trace.record["events"], NOTES, True)
        assert result["eligible"] and result["preview"] == PREVIEW
        assert result["signal"]["note_term"] == "SP"
        assert [e["previews"] for e in trace.record["events"] if e["event"] == "candidate"] == [
            [PREVIEW]
        ]
        assert not trace.local
    finally:
        reader.cancel()
        with suppress(asyncio.CancelledError):
            await reader


def pair():
    return [
        dict(event="candidate", turn=4, at=800, text=PRIMARY, previews=[PREVIEW], ordinary=False),
        dict(event="minimum_pause", turn=4, at=900),
    ]


@pytest.mark.parametrize("mode", ["withheld", "different", "missing", "split", "inverted", "failed"])
def test_single_gate_is_mandatory(mode):
    events = pair()
    if mode == "withheld":
        events.append(dict(event="withheld"))
    elif mode == "different":
        events[1]["turn"] += 1
    elif mode == "missing":
        events.pop()
    elif mode == "split":
        events += pair()
    elif mode == "inverted":
        events[0]["at"] = 1000
    result = p.disposition(events, NOTES, mode != "failed")
    assert not result["eligible"] and not result["signal"]


def test_reference_only_affects_the_last_stage():
    row = p.disposition(pair(), NOTES, True)
    case = dict(target=PREVIEW, near=PRIMARY, letters="SP")
    assert p.grade(row, case, "target")["outcome"] == "potential"
    assert p.grade(row, case, "near")["outcome"] == "false"
    assert p.grade(dict(row, primary=PREVIEW), case, "target")["outcome"] == "redundant"
    assert p.grade(row, dict(case, letters="AB"), "target")["outcome"] == "other"


def test_partial_ledger_keeps_all_offers_and_rejects_mutation(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "speak", lambda *_: np.ones(650, dtype=np.float32) * 0.25)
    spec = p.plan(tmp_path, render=True)
    assert spec == p.plan(tmp_path, render=False)
    lock = tmp_path / "plan.json"
    lock.write_text(json.dumps(spec))
    log = tmp_path / "observed.jsonl"
    key = spec["blocks"][0]
    rec = dict(events=pair(), sent=key["sha"], requested=key["sha"])
    with log.open("w") as out:
        p.durable(out, dict(block=key["name"], started=True))
        p.durable(out, dict(block=key["name"], record=rec))
        p.durable(out, dict(block=spec["blocks"][1]["name"], started=True))
    ledger = p.review(spec, log)
    assert list(ledger) == [key["name"]]
    rows = p.proposals(spec, ledger, p.material())
    assert len(rows) == 72 and sum(r["error"] == "MissingBlock" for r in rows) == 60
    evidence = tmp_path / "proposals.json"
    evidence.write_text(json.dumps(dict(rows=rows, log=sha(log), plan=sha(lock))))
    sealed = sha(evidence)
    p.report(tmp_path, spec, sealed, tmp_path / "out")
    with (tmp_path / "out/items.csv").open() as source:
        assert len(list(csv.DictReader(source))) == 72
    with pytest.raises(ValueError, match="records changed"):
        p.report(tmp_path, spec, "wrong", tmp_path / "changed")
    with log.open("a") as out:
        p.durable(out, dict(block=key["name"], started=True))
    with pytest.raises(ValueError, match="order"):
        p.review(spec, log)
    with pytest.raises(ValueError, match="exact stream"):
        p.proposals(spec, {key["name"]: dict(rec, sent="other")}, p.material())
