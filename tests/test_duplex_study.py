"""Fault and recording tests, no provider, paid keys or model."""

import numpy as np
import pytest

from bench import duplex_study as d


def receipt():
    return dict(
        status="recorded",
        before={"openai": 180},
        after={"openai": 280},
        ledger={"openai": dict(posted=100, unresolved=0, reserved=3000)},
        events=[dict(event="rejected_packet", hello=True)],
        network={
            "gaps": [],
            "bridge": {
                **dict.fromkeys(
                    "input_errors input_overflows output_overflows early_return_samples signal_after_stop unsubmitted_samples unsent_packets packet_delta".split(),
                    0,
                ),
                "sent_packets": 1,
                "submitted_samples": 100,
                "silence_after_stop": 240,
            },
        },
        voice=[dict(kind=k) for k in ("reserve", "ready", "settlement")]
        + [dict(kind="stopped", settled=True, waiting=0, packets=1, emitted=200)],
        stereo="test",
        forward="test",
    )


@pytest.mark.parametrize(
    "samples,expected",
    [
        (-1, (False, False, False)),
        (0, (True, True, False)),
        (959, (True, True, False)),
        (960, (True, True, True)),
        (23039, (True, True, True)),
        (23040, (True, True, False)),
        (23999, (True, True, False)),
        (24000, (True, False, False)),
    ],
)
def test_integer_timing(samples, expected):
    turn = dict(first=80000 + samples, end=80000)
    result = d.timing(turn, True)
    assert tuple(result[k] for k in ("timed", "center", "strict")) == expected
    assert not d.timing(turn, False)["strict"]


def test_no_audio():
    assert d.timing({}, True)["ms"] is None
    assert d.call_faults({}) == ["missing"]


@pytest.mark.parametrize(
    "key",
    "input_errors input_overflows output_overflows early_return_samples signal_after_stop unsubmitted_samples unsent_packets packet_delta".split(),
)
def test_transport_fault(key):
    r = receipt()
    assert not d.call_faults(r)
    r["network"]["bridge"][key] = 1
    assert key in d.call_faults(r)


def test_receipts_and_rejected_audio():
    r = receipt()
    r["events"][0]["hello"] = False
    r["voice"][-1]["waiting"] = 1
    r["voice"].append(dict(kind="tail_audio"))
    r["network"]["gaps"] = [[1, -128], [1, 128]]
    r["after"]["deepgram"] = 1
    assert set(d.call_faults(r)) == {
        "unidentified_input",
        "unfinished_stream",
        "tail_audio",
        "ledger",
        "recorder_gap",
    }


def test_tone_before_request_cannot_be_skipped():
    rng = np.random.default_rng(573)
    x = np.zeros((48000, 2), dtype="<i2")
    clip = rng.normal(0, 0.07, 12000).astype("f4")
    t = [dict(text="test", end_ms=230)]
    x[12000:24000, 0] = np.rint(32768 * clip)
    x[4800:7400, 1] = 8000
    x[30500:33000, 1] = 8000
    x[12000:14000, 0] = 0
    faults = []
    r = receipt()
    r["offsets"] = [12000]
    d.opening(r, x, dict(turns=t), [clip], faults)
    assert t[0]["first"] > t[0]["end"]
    assert "before_first_prompt" in faults and "correlation" in faults


def test_adverse_review_and_setup_never_count():
    row = dict(group="setup", **d.timing(dict(first=2400, end=200), True))
    a = dict(opening="yes", complete="yes", clear="yes", note="Full answer")
    b = dict(a, clear="no", note="Missing last word")
    assert not d.decision(row, [a])["success"]
    row["group"] = "repair"
    assert d.decision(row, [a])["success"]
    assert not d.decision(row, [a, b])["success"]
    assert d.decision(row, [a, b])["disagree"]
    assert not d.decision(row, [])["heard_good"]


def test_listening_tamper(tmp_path):
    data = d.encode(np.zeros((20, 2), dtype="<i2"))
    item = dict(
        id="q",
        question="An ordinary question",
        hash=d.hashlib.sha256(data).hexdigest(),
        **dict.fromkeys(d.GRADE, ""),
    )
    items = {"q": ((1, 1), data)}
    lists = [[item], [], []]
    d.blind(tmp_path, lists, items)
    p = tmp_path / "review" / "1"
    grade = dict(item, opening="yes", complete="no", clear="no", note="A clipped answer")
    d.sheet(p / "graded.csv", [grade])
    assert d.apply_grades(tmp_path, lists, items)[(1, 1)][0]["complete"] == "no"
    (p / "q.flac").write_bytes(data + b"!")
    with pytest.raises(ValueError, match="listening audio"):
        d.apply_grades(tmp_path, lists, items)
    grade.update(question="A substituted question")
    (p / "graded.csv").unlink()
    d.sheet(p / "graded.csv", [grade])
    with pytest.raises(ValueError, match="material"):
        d.apply_grades(tmp_path, lists, items)


def test_missing_and_extra_attempts(tmp_path):
    p = tmp_path / "attempts.jsonl"
    spec = {"calls": [dict(call=1), dict(call=2)]}
    with p.open("w") as f:
        d.durable(f, dict(call=1, state="started"))
    assert d.verify(tmp_path, spec, d.sha(p)) == {}
    original = d.sha(p)
    p.write_text('{"call":2,"state":"started"}\n')
    with pytest.raises(ValueError, match="hash"):
        d.verify(tmp_path, spec, original)
    with pytest.raises(ValueError, match="order"):
        d.verify(tmp_path, spec, d.sha(p))


def test_packet_time_is_separate_from_return_clock(tmp_path):
    p = tmp_path / "1"
    p.mkdir()
    y = np.zeros(12000, dtype="<i2")
    y[7200:9400] = 400
    d.sf.write(p / "forward.flac", y, 24000)
    r = dict(packets=[(10000000, 7200), (52000000, 4800)], events=[dict(event="pcm_uplink", ns=2000000)])
    assert d.playout(tmp_path, 1, r) == 50.0
    r["packets"].pop()
    with pytest.raises(ValueError, match="output"):
        d.playout(tmp_path, 1, r)


@pytest.mark.parametrize("damage", ["none", "rounding", "missing", "outside", "one", "drift"])
def test_correlated_input_still_requires_intact_pcm(damage, monkeypatch):
    rng = np.random.default_rng(84399)
    clip = rng.normal(0, 0.06, 60000).astype("f4")
    x = np.zeros((92000, 2), dtype="<i2")
    # Web Audio uses Math.round (ties to positive infinity).
    x[12000:72000, 0] = np.floor(32768 * clip.astype("f8") + 0.5)
    x[80500:85000, 1] = 3400
    t = [dict(text="a test", end_ms=1200)]
    if damage == "rounding":
        x[12000:72000:2, 0] -= 1
    if damage == "missing":
        x[56000:56480, 0] = 0
    if damage == "one":
        x[62001, 0] += 2
    if damage == "outside":
        x[4000, 0] = -32768
    if damage == "drift":
        score = d.score

        def shifted(*args):
            score(*args)
            t[0]["end"] += 1

        monkeypatch.setattr(d, "score", shifted)
    faults = []
    d.opening(dict(receipt(), offsets=[12000]), x, dict(turns=t), [clip], faults)
    turn = t[0]
    assert turn["aligned"] and turn["whole"] >= 0.98 and 0 < turn["first"] - turn["end"] < 24000
    assert d.timing(turn, not faults)["strict"] == (damage in {"none", "rounding"})
    assert ("mic_integrity" in faults) == (damage not in {"none", "rounding"})


def test_periodic_tail_cannot_hide_a_real_overlap():
    rng = np.random.default_rng(73)
    mic = rng.integers(-12000, 12000, 72000, dtype=np.int16)
    block = np.random.default_rng(91).integers(-6000, 6000, 480, dtype=np.int16)
    mic[-26400:] = np.tile(block, 55)
    mic[-26400:-24000] = np.rint(1.2 * mic[-26400:-24000])
    start = 14400
    end = start + len(mic)
    t = [dict(text="repeating tail", end_ms=1500)]
    x = np.zeros((end + 30000, 2), dtype=np.int16)
    x[start:end, 0] = mic
    x[end - 960 : end + 16400, 1] = 5000
    faults = []
    d.opening(dict(receipt(), offsets=[start]), x, dict(turns=t), [mic.astype("f4") / 32768], faults)
    assert t[0]["aligned"] and t[0]["whole"] > 0.999
    assert t[0]["first"] < end and t[0]["first"] > t[0]["end"]
    assert t[0]["mic_changed"] == 0 and t[0]["drift_samples"] == -2400
    assert "mic_integrity" in faults and not d.timing(t[0], not faults)["strict"]


def test_distinct_clips_require_quiet_gaps_and_correct_extent():
    clips = [np.array([-1, 0.5, 1], dtype="f4"), np.array([0.25, -0.25], dtype="f4")]
    x = np.array([0, -32768, 16384, 32767, 0, -1, 8192, -8192, 0], dtype=np.int16)
    details, outside = d.verify_clips(x, clips, [1, 6])
    assert [a["mic_changed"] for a in details] == [0, 0] and not outside
    x[4] = 2
    x[8] = -32768
    assert d.verify_clips(x, clips, [1, 6])[1] == 2
    for starts in ([1, 2], [6, 1], [-1, 6], [1, 8], [1], [1, 6, 9]):
        with pytest.raises(ValueError):
            d.verify_clips(x, clips, starts)
