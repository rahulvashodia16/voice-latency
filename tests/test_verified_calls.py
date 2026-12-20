"""No lost words may enter an input or earn a normal-response pass."""

import json

import numpy as np
import pytest

from bench import verified_calls as maker
from bench.verified_review import events_for, inspect, verify_panel
from tests.test_outcomes import rate, raw


@pytest.mark.parametrize(
    ("cut", "recovery"), [(True, False), (False, True), (True, True), (False, False)]
)
def test_lost_audio_and_repeat_cannot_receive_ordinary_credit(cut, recovery):
    offer = raw(1, 250)
    offer.update(index=1, arm="verified")
    e = [{"event": "missed_question_sent", "ns": 1}] if recovery else []
    assert rate(offer)["success"]
    row = inspect(offer, e, cut)
    assert row["cut"] == cut and row["missed_question_sent"] == int(recovery)
    decision = rate(offer)
    assert decision["success"] == decision["correct"] == (not cut and not recovery)
    assert decision["quality"]


def test_diagnostics_use_actual_turn_windows_and_do_not_relabel_ambiguous_times():
    call = dict(
        turns=[{"ns": 5}, {"ns": 10}],
        events=[
            {"event": "release", "ns": 4},
            {"event": "source_check_started", "ns": 5},
            {"event": "source_check_started", "ns": 6},
            {"event": "source_checked", "ns": 8},
            {"event": "release", "ns": 10},
        ],
    )
    e = events_for(call, 1)
    item = dict(uid=1, worker="a", arm="ask", recorded=True, failures=[], index=1)
    d = inspect(item, e, False)
    assert d["release"] == 0 and d["private_plan_ms"] is None
    assert d["source_checked"] == 1 and d["source_check_started"] == 2
    assert events_for(call, 2) == [call["events"][-1]]


def test_render_keeps_input_and_reference_separate(tmp_path, monkeypatch):
    monkeypatch.setattr(maker, "speak", lambda text, voice: np.full(maker.RATE, 0.15, dtype=np.float32))
    cases = [dict(text=f"Question {i}?", reference=f"Criterion {i}") for i in range(10)]
    cases[1]["lost"] = "PRIVATE CORRECTION"
    cases[7]["correction"] = "Audible replacement"
    raw = dict(notes="Only call notes", turns=cases)
    source, folder = tmp_path / "raw.json", tmp_path / "clips"
    source.write_text(json.dumps(raw))
    maker.build(source, folder, "voice")
    manifest = folder / "input.json"
    assert "PRIVATE CORRECTION" not in manifest.read_text()
    assert "Criterion" not in manifest.read_text() and "Audible replacement" in manifest.read_text()
    assert "PRIVATE CORRECTION" not in (folder / "review-only.json").read_text()
    assert verify_panel(source, manifest, {}) == cases
    short, x = maker.render(cases[1], "voice")
    assert short == cases[1]["text"] and len(x) == maker.RATE + round(maker.RATE * 0.310) + round(
        maker.RATE * 0.075
    )
    assert np.count_nonzero(x[maker.RATE : maker.RATE + round(maker.RATE * 0.310)]) == 0
    (folder / "02.flac").write_bytes(b"Different audio")
    with pytest.raises(ValueError):
        verify_panel(source, manifest, {})
