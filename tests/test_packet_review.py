"""The neutral packet audit must refuse lost confirmations, samples and spend."""

import hashlib
import json

import numpy as np
import pytest
import soundfile as sf

from bench import packet_review as audit
from workers.voice_streams import ProviderFault


def replies():
    model = audit.PROFILES["luna-default"][0]
    phrase = "Six."
    return dict(
        output=phrase,
        events=[
            dict(type="response.output_text.delta", at=40, delta="S"),
            dict(type="response.output_text.delta", at=50, delta="ix."),
            dict(type="response.output_text.done", at=80, text=phrase),
            dict(
                type="response.completed",
                at=85,
                response=dict(model=model, output_text=phrase, status="completed"),
            ),
        ],
    )


def speech(root, n):
    pcm = np.arange(96, dtype="<i2") * 27
    path = root / f"{n}.flac"
    sf.write(path, pcm, 24000, subtype="PCM_16")
    return dict(
        n=n,
        recording=path.name,
        sha256=audit.sha(path),
        samples=len(pcm),
        events=[
            dict(
                at=25 + i * 2,
                samples=len(x),
                pcm_sha256=hashlib.sha256(x.tobytes()).hexdigest(),
                alignment=dict(chars=["A", "."], charStartTimesMs=[0, 1], charDurationsMs=[1, 1])
                if i == 0
                else None,
                isFinal=True if i == 2 else None,
            )
            for i, x in enumerate((pcm[:48], pcm[48:], pcm[:0]))
        ],
    )


def test_different_fragments_against_exact_terminal():
    row = dict(profile="luna-default")
    record = replies()
    info = audit.read_text(row, record)
    assert info["mutations_rejected"] == info["deltas"] == 2
    record["events"].pop(2)
    assert audit.read_text(row, record)["mutations_rejected"] == 2
    del record["events"][-1]["response"]["output_text"]
    assert audit.read_text(row, record)["mutations_rejected"] == 0
    record["events"].pop()
    with pytest.raises(ValueError):
        audit.read_text(row, record)
    changed = replies()
    changed["events"][2]["text"] = "7."
    with pytest.raises(ProviderFault):
        audit.read_text(row, changed)


@pytest.mark.parametrize(
    "bad", ["hash", "size", "terminal", "identity", "missing", "extra", "offset", "alias"]
)
def test_reject_mismatched_voice_evidence(tmp_path, bad):
    row = dict(action="regular", text="A.")
    record = speech(tmp_path, 0)
    info = audit.read_voice(tmp_path, row, record)
    assert info["packets"] == 2 and info["source_present"] == 1 and info["source_matched"] is True
    assert info["source_within_packet"] == 1 and info["normalized_matched"] is None
    event = record["events"][0]
    if bad == "hash":
        event["pcm_sha256"] = "wrong"
    if bad == "size":
        event["samples"] = 49
    if bad == "terminal":
        event["isFinal"] = True
    if bad == "identity":
        record["recording"] = "1.flac"
    if bad == "missing":
        record["events"].pop()
    if bad == "extra":
        record["events"].insert(0, event)
    if bad == "offset":
        record["samples"] += 1
    if bad == "alias":
        record["events"][-1]["is_final"] = None
    with pytest.raises(ValueError):
        audit.read_voice(tmp_path, row, record)


@pytest.mark.parametrize(
    "timing,end",
    [
        (dict(char_start_times_ms=[0, 1], char_durations_ms=[1, 2]), 3),
        (dict(charStartTimesMs=[1, 2], charDurationsMs=[1, 2]), 4),
        (dict(character_start_times_seconds=[0, 0.2], character_end_times_seconds=[0.1, 0.3]), 300),
        (dict(charStartTimesMs=[10, 9], charDurationsMs=[1, 1]), None),
        (dict(charStartTimesMs=[0, 1], charDurationsMs=[1]), None),
        (dict(charStartTimesMs=[0, float("nan")], charDurationsMs=[1, 1]), None),
        (dict(character_start_times_seconds=[0, 0.2], character_end_times_seconds=[0.1, 0.1]), None),
    ],
)
def test_keep_absent_or_unusable_timing_separate_from_text(timing, end):
    assert audit.characters(dict(characters=["a", "b"], **timing)) == ("ab", end)


def test_reconcile_and_replay_entire_schedule(tmp_path):
    jobs = audit.schedule()
    units = sum(len(row["text"]) + 2 for row in jobs if row["action"] != "response")
    plan = {"schedule": jobs, "source": audit.sources(), "units": units, "before": {"openai": 14, "deepgram": 3}}
    cost = {
        "ledger": {
            "openai": dict(reserved=10, posted=2, unresolved=5),
            "elevenlabs": dict(reserved=units * 180, posted=0, unresolved=units * 180),
        },
        "after": {"openai": 21, "deepgram": 3, "elevenlabs": units * 180},
    }
    audit.write(tmp_path / "plan.json", plan)
    audit.write(tmp_path / "cost.json", cost)
    records = []
    for i, row in enumerate(jobs):
        records.append(dict(n=i, state="start"))
        if row["action"] == "response":
            r = replies()
            r["events"][-1]["response"]["model"] = audit.PROFILES[row["profile"]][0]
        else:
            r = speech(tmp_path, i)
        records.append(dict(r, n=i, state="received"))
    log = tmp_path / "events.jsonl"
    log.write_text("".join(json.dumps(r) + "\n" for r in records))
    audit.report(tmp_path, tmp_path / "out")
    report = json.loads((tmp_path / "out" / "summary.json").read_text())
    assert report["responses"] == len(jobs) - 6 and report["syntheses"] == 6
    assert report["rejected"] == 2 * report["responses"]
    assert report["costs"]["openai"]["estimated_micros"] == 7
    assert report["sources"] == plan["source"]
    clean = (tmp_path / "plan.json").read_bytes()
    plan["source"]["workers/response_text.py"] = "x"
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    with pytest.raises(ValueError, match="source"):
        audit.report(tmp_path, tmp_path / "changed")
    assert not (tmp_path / "changed").exists()
    (tmp_path / "plan.json").write_bytes(clean)
    cost["after"]["deepgram"] += 1
    with pytest.raises(ValueError):
        audit.verify_cost(plan, cost)
    records[3]["n"] = 2
    log.write_text("".join(json.dumps(r) + "\n" for r in records))
    with pytest.raises(ValueError):
        audit.report(tmp_path, tmp_path / "out2")
