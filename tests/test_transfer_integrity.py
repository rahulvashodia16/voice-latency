"""Synthetic checks for transfer grading and interrupted audit dispatch."""

from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from bench import transfer_trial as trial


@pytest.mark.parametrize(
    "issue", ["none", "rounding", "changed", "gap", "outside", "tail", "short", "format"]
)
def test_isolated_question_integrity(tmp_path, issue):
    rng = np.random.default_rng(8412)
    clip = rng.integers(-4000, 4000, 72000, dtype=np.int16)
    x = np.zeros((96000, 2), dtype="i2")
    x[12000:84000, 0] = clip
    x[88000:, 1] = 2300
    t = dict(caller_start=12000, drift_samples=int(issue == "tail"))
    if issue == "rounding":
        x[:, 0] -= 1
    if issue == "changed":
        x[55000, 0] += 2
    if issue == "gap":
        x[83000:83480, 0] = 0
    if issue == "outside":
        x[300, 0] = -32768
    if issue == "short":
        x = x[:83999]
    path = tmp_path / "test.flac"
    sf.write(path, x, 48000, subtype="PCM_24" if issue == "format" else "PCM_16")
    assert trial.check_mic(path, clip.astype("f4") / 32768, t) == (issue in {"none", "rounding"})
    if issue == "tail":
        assert t["mic_changed"] == 0
    if issue == "gap":
        assert t["mic_changed"] >= 479


@pytest.mark.parametrize(
    "reason", ["continuation", "speech_start", "resumed", "control_stop", "endpoint_abandoned"]
)
def test_withdrawal_checks_every_later_phrase(reason):
    def line(*kinds):
        return [dict(event=k, text="Same words.") for k in kinds]

    assert trial.withdrawn_release(line("flux_trigger", reason, "release"))
    assert trial.withdrawn_release(line("flux_trigger", "release", reason, "release"))
    assert not trial.withdrawn_release(line("flux_trigger", "release", reason))
    assert not trial.withdrawn_release(line("flux_trigger", reason, "flux_trigger", "release"))
    assert not trial.withdrawn_release(line(reason, "flux_trigger", "release"))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "issue", ["deleted", "modified", "unbound", "duplicate", "intact", "interleaved"]
)
async def test_resume_verifies_any_posted_audit_before_dispatch(tmp_path, monkeypatch, issue):
    folder = tmp_path / "calls"
    folder.mkdir()
    audio = folder / "call.json"
    out = audio.with_suffix(".audit.json")
    out.write_bytes(b"immutable")
    journal = tmp_path / "audit.jsonl"
    before = dict.fromkeys(trial.CAPS, 0)
    amount = dict(before, deepgram=20000)
    first = dict(file=audio.name, state="start", before=before, expected=20000)
    second = dict(
        file=audio.name,
        state="posted",
        after=amount,
        ledger_delta=amount,
        transcript=trial.trial.sha(out),
    )
    events = [first, second]
    if issue == "deleted":
        out.unlink()
    if issue == "modified":
        out.write_bytes(b"changed")
    if issue == "unbound":
        second.pop("transcript")
        second["transcript"] = None
    if issue == "duplicate":
        events.append(dict(first))
    if issue == "interleaved":
        extra = dict(amount, openai=180)
        events.extend(
            [
                dict(first, file="next.json", before=extra),
                dict(
                    second,
                    state="failed",
                    file="next.json",
                    after=extra,
                    ledger_delta=before,
                    transcript=None,
                ),
            ]
        )
    journal.write_bytes(b"".join(trial.encode(e) for e in events))
    args = SimpleNamespace(resume=True, calls_sha="a", schedule_sha="b")
    submitted = []

    async def submit(*args, **kw):
        submitted.append(args)
        raise AssertionError("A posted request must never be submitted again")

    for field, value in dict(
        RUN=tmp_path,
        OUT=folder,
        AUDITS=journal,
        check_calls=lambda *_: None,
        paths=lambda *_: {},
        evidence=lambda *_: {"recordings": {}},
        verify=lambda *_: None,
        totals=lambda: amount,
        outcomes=SimpleNamespace(audit=lambda *_: []),
        cloud_review=SimpleNamespace(
            journal_paths=lambda *_: [audio], check=lambda *_: ({"rate": 48000}, [0]), transcribe=submit
        ),
    ).items():
        monkeypatch.setattr(trial, field, value)
    if issue in {"intact", "interleaved"}:
        await trial.audit(args, {})
        assert trial.audit_cost() == (20000 if issue == "intact" else None)
    else:
        with pytest.raises((FileNotFoundError, ValueError)):
            await trial.audit(args, {})
        assert not (tmp_path / "audit.lock.json").exists()
    assert not submitted
