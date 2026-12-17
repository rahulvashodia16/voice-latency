import numpy as np
import pytest

from bench.scoring import analyze, answer_ok, on_time, speech_regions, stages, unsupported


def test_extra_claims_are_visible_without_changing_target_fact():
    assert unsupported("five", "Five PM daily.") and answer_ok("five", "Five PM daily.")
    assert unsupported("slot", "You're booked for Thursday at three!")
    assert not unsupported("five", "At five PM.")
    assert unsupported("nine", "We start at nine every morning.")
    assert not unsupported("nine", "We start at nine in the morning.")


@pytest.mark.parametrize("start,length", [(0, 0), (1250, 1), (8000, 60)])
def test_noise_and_click(start, length):
    data = np.random.default_rng(2026).normal(0, 0.0005, 16000)
    data[start : start + length] = 0.9
    assert speech_regions(data, 16000) == []


@pytest.mark.parametrize("gap", [-100, 0, 100, 450, 499, 500, 501, 750])
def test_early_and_strict_threshold(gap):
    sr = 48000
    pcm = np.zeros((sr * 2, 2), dtype=np.int16)
    onset = sr + 48 * gap
    pcm[onset : onset + 6000, 1] = 230
    score = analyze(
        dict(rate=sr, inputEnd=sr), pcm, [{"event": "answer", "text": "Five PM."}], {"goal": "five"}
    )
    assert score["first_content_ms"] == gap
    assert score["passed"] == (0 <= gap < 500)


def test_pcm_quantization_noise_is_silence_even_at_low_peak():
    track = np.zeros(16000, dtype=np.int16)
    track[2000:9000:2] = 2
    track[2001:9000:2] = -1
    for floor in (0.0015, 0.003, 0.006):
        assert not speech_regions(track, 16000, floor=floor)
        quiet = np.zeros(16000, dtype=np.float64)
        quiet[2000:8960] = 0.01
        assert speech_regions(quiet, 16000, floor=floor) == [(2000, 8960)]


def test_missing_and_incorrect_are_failures():
    pcm = np.zeros((16000, 2), dtype=np.int16)
    meta = dict(inputEnd=5000, rate=16000)
    goal = dict(goal="nine")
    assert not on_time(None, True)
    assert analyze(meta, pcm, [], goal)["status"] == "silent"
    pcm[6500:9000, 1] = 5000
    assert not analyze(meta, pcm, [dict(event="answer", text="Five PM.")], goal)["passed"]
    assert not analyze(meta, pcm, [dict(event="answer", text="Um, nine AM.")], goal)["passed"]
    assert not analyze(meta, pcm, [dict(event="answer", text="Nine AM.")] * 2, goal)["passed"]


@pytest.mark.parametrize(
    "goal,text,valid",
    [
        ("five", "We close at five PM.", True),
        ("five", "We open at five AM.", False),
        ("confirm", "Thursday at three is confirmed.", True),
        ("slot", "Wednesday at three.", False),
        ("slot", "Thursday at three isn't available?", False),
        ("clarify", "What day do you mean?", True),
        ("clarify", "Thursday at three works.", False),
        ("hours", "Nine AM to five PM.", True),
        ("slot", "Thursday at three PM is available. Shall I book it?", True),
        ("slot", "Thursday at three isn't available.", False),
        ("slot", "Thursday at three?", False),
        ("confirm", "Thursday at three is available. Confirm?", False),
        ("five", "We close at five a.m.", False),
        ("hours", "Nine PM to five AM", False),
    ],
)
def test_facts(goal, text, valid):
    assert answer_ok(goal, text) is valid


def test_measure_speculation_as_signed_time():
    e = [
        dict(event=k, ns=n * 1000000)
        for k, n in [
            ("proposal", 300),
            ("llm_request", 310),
            ("provider_end", 500),
            ("first_token", 600),
        ]
    ]
    assert stages(e)["proposal_lead_ms"] == 200
    assert stages(e)["request_vs_end_ms"] == -190
    assert stages(e)["model_ms"] == 290


def test_cancelled_draft_is_not_the_request_that_made_the_first_word():
    signals = [
        ("proposal", 80, 0),
        ("llm_request", 100, 1),
        ("cancelled", 300, 1),
        ("proposal", 390, 1),
        ("llm_request", 400, 2),
        ("provider_end", 500, 2),
        ("first_token", 800, 2),
        ("answer", 1600, 2),
    ]
    events = [
        dict(
            event=key,
            ns=at * 1000000,
            turn_id=1,
            attempt_id=attempt,
            text="Answer" if key == "answer" else "",
        )
        for key, at, attempt in signals
    ]
    s = stages(events)
    assert (s["requests"], s["model_ms"], s["request_vs_end_ms"], s["proposal_lead_ms"]) == (
        2,
        400,
        -100,
        110,
    )


def test_threshold_review_varies_both_sides_without_changing_primary_mark(monkeypatch):
    from bench import run
    from bench.stats import summarize

    monkeypatch.setattr(run, "alternate_ends", lambda clip: (16000, 15680))
    pcm = np.zeros((30000, 2), dtype=np.int16)
    pcm[23840:28000, 1] = 1400
    record = dict(
        clock={"inputEnd": 16000, "rate": 16000},
        fixture={"end": 16000, "rate": 16000},
        row={"clip_id": "dev-simple-01"},
    )
    b = run.boundary_check(record, pcm)
    assert b["standard_ms"] == 490 and b["range_high_ms"] == 510 and b["crosses_500"]
    report = summarize([dict(valid=True, passed=True, status="ok", **b)])
    assert report["passed"] == 1 and report["inconclusive"] == 1 and report["stable_passed"] == 0
    record["row"]["clip_id"] = "dev-noise-01"
    assert not run.boundary_check(record, pcm)["crosses_500"]
