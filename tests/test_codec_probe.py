import json

import numpy as np
import pytest

from bench.codec_probe import echo_delay, edits, inputs, inspect_capture, words
from bench.device_results import DEST


def test_echo_delay_uses_sample_clock_and_rejects_unrelated_audio():
    noise = np.random.default_rng(31).integers(-6000, 6000, size=(12000, 2), dtype=np.int16)
    with pytest.raises(ValueError, match="No reliable"):
        echo_delay(noise, 80, 2400)
    noise[1634:4034, 1] = noise[80:2480, 0] // 2
    assert echo_delay(noise, 80, 2400) == {"echo_ms": 194.25, "echo_correlation": 1.0}


def test_case_contractions_dont_count_twice():
    assert words("I’m here! It'S me.") == ["im", "here", "its", "me"]
    assert edits(["a"], []) == edits([], ["a"]) == 1
    assert edits(words("Show me places nearby"), words("Show the city nearby now")) == 3


@pytest.mark.parametrize("name", ["normal", "shorter"])
def test_recorded_sip_echo(name):
    folder = DEST / ("echo-" + name)
    info = inspect_capture(folder, name == "shorter")
    assert len(info["spans"]) == 18
    if name != "normal":
        return
    rows = json.loads((folder / "decode.json").read_text())
    retry = json.loads((folder / "recovered.json").read_text())
    expected = {
        (source, scene, turn, offset): q
        for source in ("sip", "original")
        for scene, turn, q, _ in inputs(folder, source)
        for offset in (0, 8, 16, 24)
    }
    assert len(rows) == len(expected) == 144
    for row, after in zip(rows, retry, strict=True):
        question = expected.pop((row["source"], row["scene"], row["turn"], row["offset_ms"]))
        assert question == row["question"]
        assert len(words(question)) == row["words"]
        assert edits(words(question), words(row["recognized"])) == row["edits"]
        for k in ("source", "scene", "turn", "offset_ms", "question", "words"):
            assert row[k] == after[k]
        assert edits(words(question), words(after["recognized"])) == after["edits"]
        assert 0 <= after["recovered"] <= after["retries"]


def test_acoustic_experiment_includes_all_variants_and_retry_controls():
    from bench.acoustic_screen import SETTINGS

    rows = json.loads((DEST / "acoustic-extended.json").read_text())
    retry = json.loads((DEST / "acoustic-retry.json").read_text())
    expected = {
        (route, scene, n, offset)
        for route in ("clean", "codec")
        for scene, size in (("conversation", 8), ("transfer", 10))
        for n in range(1, size + 1)
        for offset in (0, 8, 16, 24)
    }

    def key(t):
        return t["route"], t["scene"], t["turn"], t["offset_ms"]

    all_cases = {(key(r), (r["lead_ms"], r["dither"])) for r in rows}
    assert len(rows) == len(all_cases) == len(expected) * len(SETTINGS)
    assert all_cases == {(k, s) for k in expected for s in SETTINGS}
    assert len(retry) == len(expected) and {key(r) for r in retry} == expected
    for r in rows + retry:
        assert edits(words(r["question"]), words(r["recognized"])) == r["edits"]
        assert len(words(r["question"])) == r["words"]
    for route in ("clean", "codec"):
        base = [r for r in rows if r["route"] == route and r["lead_ms"] is None and not r["dither"]]
        fixed = [r for r in retry if r["route"] == route]
        assert sum(not r["recognized"] for r in base) == (18 if route == "codec" else 0)
        assert all(r["recognized"] for r in fixed)
        assert sum(r["words"] for r in fixed) == 624
        assert sum(r["edits"] for r in base) == (140 if route == "codec" else 2)
        assert sum(r["edits"] for r in fixed) == (9 if route == "codec" else 2)
