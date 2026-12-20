import hashlib
import json

import pytest

from bench.uncommitted import ledger, summary, timing


def sample(**updates):
    return dict(
        dict(
            file="question.wav",
            reference="tea",
            end_ms=500,
            commit=750,
            finished=940,
            deltas=[[450, " T"], [650, "ea"], [750, " for"], [890, " two"]],
            text="Tea for two.",
            sha256=hashlib.sha256(b"wave").hexdigest(),
            model="gpt-live-transcribe",
            delay="minimal",
        ),
        **updates,
    )


def test_growth_after_exact_word_and_excluded_commit():
    row = timing(sample())
    assert row["reference_first_ms"] == 150
    assert row["reference_through_commit_ms"] is None
    assert row["transcript_first_ms"] is None
    assert row["deltas_before"] == row["deltas_after_or_at"] == 2
    assert timing(sample(commit=650))["reference_first_ms"] is None


def test_boundaries_duplicates_and_punctuation():
    row = timing(sample(deltas=[[500, " Tea"], [510, "!"]], text="Tea."))
    assert row["transcript_through_commit_ms"] == row["reference_first_ms"] == 0
    totals = list(summary([timing(sample()), row, timing(sample(commit=650))]))
    assert totals[0]["by_0_ms"] == totals[0]["by_120_ms"] == 1
    assert totals[0]["by_250_ms"] == totals[0]["before_commit"] == 2
    assert totals[1]["before_commit"] == totals[2]["before_commit"] == 1
    assert totals[0]["n"] == 3


@pytest.mark.parametrize(
    "params",
    [
        dict(commit=1000),
        dict(end_ms=True),
        dict(deltas=[[401, "tea"], [399, " for two"]]),
        dict(deltas=[[float("nan"), "tea for two"]]),
        dict(deltas=[[960, "tea for two"]]),
        dict(text="tree for two"),
        dict(reference=""),
        dict(error="timeout"),
    ],
)
def test_reject_invalid_observations(params):
    with pytest.raises(ValueError):
        timing(sample(**params))


def test_replay_requires_exact_source_and_once_per_clip(tmp_path):
    manifest = tmp_path / "input.json"
    manifest.write_text(json.dumps(dict(turns=[dict(file="question.wav", text="tea", end_ms=500)])))
    audio = tmp_path / "question.wav"
    audio.write_bytes(b"wave")
    log = tmp_path / "timings"
    log.write_text(json.dumps(sample()))
    assert ledger(manifest, [log])[0]["reference_first_ms"] == 150
    for logs in ([log, log], []):
        with pytest.raises(ValueError):
            ledger(manifest, logs)
    for key, value in (("reference", "lost"), ("end_ms", 501), ("delay", "low"), ("model", "other")):
        log.write_text(json.dumps(sample(**{key: value})))
        with pytest.raises(ValueError):
            ledger(manifest, [log])
    log.write_text(json.dumps(sample()))
    audio.write_bytes(b"different")
    with pytest.raises(ValueError):
        ledger(manifest, [log])
