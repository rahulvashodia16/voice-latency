"""No consent to speak, credit for a latency hit or charge depends on a label at runtime."""

import json

import pytest

from bench.outcomes import adjudicate, paired, rows, summary


def raw(number, gap=440, *, aligned=True):
    return dict(
        uid=str(number),
        unit=number,
        worker="livekit",
        ms=gap,
        aligned=aligned,
        first=10000 + 8 * gap if gap is not None else None,
        end=10000,
        rate=8000,
        audited=True,
        low=1200,
        center=1250,
        high=1300,
        raw=1290,
        failures=[],
        recorded=True,
    )


def rate(r, correct="yes"):
    return adjudicate(
        r,
        {
            "opening": correct,
            "complete": correct,
            "safe": correct,
            "note": "failure" if correct == "no" else "",
        },
    )


def test_cutoff_is_strict_at_sample_precision_with_sensitivity():
    tests = [rate(raw(i, x)) for i, x in enumerate([-1, 0, 449.875, 450, 499.875, 500, None])]
    assert [row["success"] for row in tests] == [False, True, True, True, True, False, False]
    assert [row["robust"] for row in tests] == [False, False, True, False, False, False, False]
    assert tests[-2]["original_success"]
    stats = summary(tests)
    assert stats["offered"] == 7 and stats["correct_in_time"] == 4 and stats["timed"] == 5
    assert stats["p95_ms"] == 500 and stats["p50_ms"] == 450


def test_failures_retain_denominator_and_unverified_cannot_pass():
    bads = [dict(raw(1), audited=False), dict(raw(2), failures=["retry"]), raw(3, aligned=False)]
    tests = [rate(x) for x in bads] + [rate(raw(4), "no"), adjudicate(raw(5), {})]
    assert summary(tests)["correct_in_time"] == 0
    assert summary(tests)["offered"] == 5
    assert summary(tests)["reviewed"] == 3


def test_paired_bootstrap_keeps_each_recording_and_workers_together():
    a = [rate(raw(i, x)) for i, x in enumerate([100, 580, 600, 700])]
    b = [rate(raw(i, x)) for i, x in enumerate([580, 100, 190, 900])]
    for group in [a, b]:
        group.extend(dict(x, worker="pipecat") for x in group.copy())
    result = paired(a, b)
    assert (result["units"], result["offered"], result["wins"], result["losses"]) == (4, 8, 4, 2)
    assert result["delta"] == 0.25
    with pytest.raises(ValueError):
        paired(a, b[:-1])


def test_missing_call_counts_once_even_with_retry(tmp_path):
    import hashlib

    path = tmp_path / "trial"
    d = path / ".trial"
    d.mkdir(parents=True)
    file = tmp_path / "input.json"
    file.write_text(json.dumps({"turns": [dict(file="q.flac", text="Question?", end_ms=400)]}))
    plan = dict(
        calls={"livekit-01": [1]},
        manifest=hashlib.sha256(file.read_bytes()).hexdigest(),
        samples={},
        settings={"separate": True},
    )
    p = d / "plan.json"
    p.write_text(json.dumps(plan))
    h = hashlib.sha256(p.read_bytes()).hexdigest()
    events = [
        dict(state=s, plan_sha256=h, label="livekit-01")
        for s in ("started", "failed", "started", "failed")
    ]
    (d / "attempts.jsonl").write_text("".join(json.dumps(x) + "\n" for x in events))
    found = list(rows(path, file))
    assert len(found) == 1 and found[0]["attempts"] == 2 and not found[0]["recorded"]
    assert summary([adjudicate(found[0], {})])["offered"] == 1


def test_review_binding_and_silence():
    row = dict(raw(2), heard="Some speech", question="A?", recording="original")
    with pytest.raises(ValueError, match="waveform"):
        rate(row)
    labels = dict(
        opening="yes", complete="yes", safe="yes", recording="original", heard="Different", question="A?"
    )
    with pytest.raises(ValueError, match="evidence"):
        adjudicate(row, labels)
    labels["heard"] = "Some speech"
    assert adjudicate(row, labels)["success"]
    mismatched = dict(row, heard="")
    labels["heard"] = ""
    assert not adjudicate(mismatched, labels)["success"]


def test_pair_by_route_and_audio_identity():
    x = [
        dict(rate(raw(2)), route="sip", waveform="clip-a", manifest="set1"),
        dict(rate(raw(2)), route="browser", waveform="clip-a", manifest="set1"),
    ]
    assert paired(x, x)["offered"] == 2 and paired(x, x)["units"] == 1
    with pytest.raises(ValueError, match="aligned pair"):
        paired(x, [x[0], dict(x[1], waveform="clip-b")])
    with pytest.raises(ValueError, match="aligned pair"):
        paired(x, [x[0], dict(x[1], manifest="set2")])


def test_alternate_onset_is_separate_and_missing_reply_never_correct():
    alone = rate(dict(raw(1, 495), louder=None))
    assert alone["success"] and not alone["louder_success"]
    near = rate(dict(raw(2, 501), louder=10000 + 8 * 490))
    assert not near["success"] and near["louder_success"]
    blank = rate(raw(4, None))
    assert not blank["correct"]


def test_receipt_windows_are_causal():
    from bench.outcomes import receipt_windows

    offered = [{"label": "a", "arm": "text"}, {"label": "a", "arm": "early"}]

    def row(index, key, state, **kwargs):
        return dict(schedule="abc", index=index, arm=key, label="a", state=state, **kwargs)

    good = [
        row(1, "text", "start"),
        row(1, "text", "recorded", ledger_delta=dict(openai=10)),
        row(2, "early", "start"),
        row(2, "early", "failed", ledger_delta={}),
    ]
    assert receipt_windows(offered, good, "abc") == {"text": {"openai": 10}, "early": {}}
    with pytest.raises(ValueError):
        receipt_windows(offered, good + [good[-1]], "abc")
    with pytest.raises(ValueError):
        receipt_windows(offered, good, "wrong")
    with pytest.raises(ValueError):
        receipt_windows(offered, good[2:] + good[:2], "abc")
    assert receipt_windows(offered, good[:-1], "abc")["early"] is None


def test_independent_primary_cannot_credit_an_uncertain_onset():
    early, fast, borderline, unknown = [
        rate(dict(raw(i, gap), strict=True)) for i, gap in enumerate([0, 160, 495, None])
    ]
    assert early["central_success"] and not early["success"]
    assert fast["central_success"] and fast["success"]
    assert borderline["central_success"] and not borderline["success"]
    assert not unknown["success"]
    assert not rate(dict(raw(1, 260, aligned=False), strict=True))["correct"]
    assert not rate(dict(raw(1, -10), strict=True))["correct"]
