"""Verify controller commitments without looking at any independent answers."""

import json

import numpy as np
import pytest
import soundfile as sf

from bench.study_guard import alignment, assessment, receipt_matches
from bench.trial import sha


def test_alignment_rejects_missing_opening_despite_intact_tail():
    clip = np.random.default_rng(13).normal(0, 0.2, 48000)
    samples = (clip * 24000).astype("int16")
    ok = alignment(samples, clip, 0, len(clip), len(clip), 24000)
    assert ok["aligned"]
    samples[:24000] = 0
    broken = alignment(samples, clip, 0, len(clip), len(clip), 24000)
    assert broken["tail_corr"] > 0.99
    assert broken["whole_corr"] < 0.9
    assert not broken["aligned"]
    assert not alignment(samples[:24000], clip, 0, len(clip), len(clip), 24000)["aligned"]


def test_assessment_requires_exact_coverage_and_intervals(tmp_path):
    clip = tmp_path / "example.wav"
    sf.write(clip, np.zeros(16000), 16000)
    entry = dict(file=clip.name, sha256=sha(clip))
    a, b, c = (tmp_path / (n + ".json") for n in ["trial", "marks", "references"])
    a.write_text(json.dumps(dict(turns=[dict(file=clip.name, end_ms=770)])))
    c.write_text(json.dumps(dict(clips=[dict(**entry, reference="some information")])))
    mark = dict(**entry, raw=810, low=760, central=770, high=780)
    valid = dict(manifest=sha(a), clips=[mark])
    b.write_text(json.dumps(valid))
    assert assessment(a, b, c)["references"] == sha(c)
    for group in [
        [],
        [mark, mark],
        [dict(mark, low=780)],
        [dict(mark, high=760)],
        [dict(mark, sha256="wrong")],
    ]:
        b.write_text(json.dumps(dict(valid, clips=group)))
        with pytest.raises(ValueError):
            assessment(a, b, c)
    with pytest.raises(ValueError):
        assessment(a, None, c)


def test_ledger_reconciliation_requires_outstanding_reservations():
    ledger = dict(openai=dict(reserved=101, posted=11, unresolved=17))
    assert receipt_matches(ledger, dict(openai=28, deepgram=0))
    assert not receipt_matches(ledger, dict(openai=11))
    assert not receipt_matches(ledger, dict(openai=28, elevenlabs=42))
    assert not receipt_matches(None, dict(openai=11))
