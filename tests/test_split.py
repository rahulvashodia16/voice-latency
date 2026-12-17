import numpy as np

from bench.scoring import analyze


def test_discarded_speculation_does_not_count_as_two_audible_answers():
    events = [
        dict(event="final", text="Tuesday"),
        dict(event="generated", text="Tuesday is full."),
        dict(event="final", text="Actually Thursday at three"),
        dict(event="answer", text="Thursday at three is free. Shall I book it?"),
    ]
    buf = np.zeros((16000, 2), np.int16)
    buf[6000:11000, 1] = 5000
    result = analyze(dict(rate=16000, inputEnd=4000), buf, events, dict(goal="slot"))
    assert result["split"] and not result["duplicate"] and result["passed"]


def test_recovery_uses_corrected_goal_and_real_audio():
    events = [dict(event="answer", text="Five PM."), dict(event="answer", text="Nine AM.")]
    pcm = np.zeros((32000, 2), np.int16)
    pcm[6000:14000, 1] = 5000
    pcm[22000:30000, 1] = 5000
    args = [
        dict(rate=16000, inputEnd=4000, interruptAt=10800),
        pcm,
        events,
        {"goal": "five"},
        {"end": 8000, "goal": "nine"},
    ]
    result = analyze(*args)
    assert result["stop_ms"] == 200 and result["recovery_ms"] == 200
    assert result["recovered"] and not result["passed"]
    pcm[22000:, 1] = 0
    assert not analyze(*args)["recovered"]


def test_clock_jump_excludes_measurement_and_preserves_audio_flag():
    samples = np.zeros((16000, 2), np.int16)
    samples[7200:14000, 1] = 5000
    for shift in (128, -128):
        r = analyze(
            dict(rate=16000, inputEnd=5000, gaps=[[6000, shift]]),
            samples,
            [dict(event="answer", text="Nine AM.")],
            dict(goal="nine"),
        )
        assert r["first_speech_ms"] is None and not r["passed"]
        assert r["status"] == "error" and r["onset_frame"] == 7200


def test_repeated_silent_preroll_shifts_both_channels_without_moving_playout():
    from bench.scoring import wav_clock

    meta = dict(rate=16000, start=2000, offset=2000, inputEnd=4096, gaps=[[512, -128], [512, 128]])
    fixed = wav_clock(meta)
    assert fixed["offset"] == 2128 and fixed["inputEnd"] == 4224
    assert fixed["start"] + fixed["inputEnd"] == meta["start"] + meta["inputEnd"]
    pcm = np.zeros((16000, 2), np.int16)
    pcm[12224:14000, 1] = 5000
    score = analyze(meta, pcm, [dict(event="answer", text="Nine AM.")], dict(goal="nine"))
    assert score["first_speech_ms"] == 500 and not score["passed"]
