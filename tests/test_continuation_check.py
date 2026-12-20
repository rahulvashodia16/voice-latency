"""Synthetic PCM and model doubles only. No microphone, ASR or network."""

import csv
import hashlib
import json
from types import SimpleNamespace

import numpy as np
import pytest

from bench import continuation_check as check


def tone(frames, level=8192):
    return np.tile(np.array([level, -level], dtype="<i2"), frames * check.FRAME // 2)


def clean():
    return np.pad(tone(65)[:-29], (0, check.RATE // 8))


def correction():
    # The first region has an internal 100 ms break. A second region after
    # 110 ms must not be smuggled into the correction or the model prefix.
    return np.concatenate((tone(10, 0), tone(8), tone(10, 0), tone(14), tone(11, 0), tone(8, 17000)))


class Decoder:
    """Miss a correction in the full read but hear it on a separate tail read."""

    def __init__(self):
        self.seen = []

    def create_stream(self):
        def accept(rate, samples):
            assert rate == check.RATE and samples.dtype == np.float32
            assert not samples[-check.PAD :].any()
            self.seen.append(samples[: -check.PAD].copy())

        return SimpleNamespace(accept_waveform=accept)

    def decode_stream(self, stream):
        samples = self.seen[-1]
        if len(samples) == check.HORIZON:
            heard = bool(np.max(samples) > 200 / 32768)
            stream.result = SimpleNamespace(text=" Again " if heard else "")
        else:
            stream.result = SimpleNamespace(
                text=" Same words.", tokens=["▁Same", "▁words", "."], timestamps=[0.1, 0.4, 0.52]
            )


def test_regions_and_intact_matched_windows():
    raw = clean()
    prefix = check.prefix_audio(raw)
    assert len(prefix) == 65 * check.FRAME
    region = check.first_region(correction())
    np.testing.assert_array_equal(region, correction()[10 * check.FRAME : 42 * check.FRAME])
    cases = list(check.suffixes(region))
    np.testing.assert_array_equal(np.concatenate([prefix, cases[0][-1]])[: len(raw)], raw)
    assert {(gap, gain) for kind, gap, gain, _ in cases if kind == "correction"} == {
        (gap, gain) for gap in (0, 100) for gain in (1, 1 / 32)
    }
    for kind, gap, gain, tail in cases:
        assert len(tail) == check.HORIZON
        assert not tail[-check.RATE :].any()
        stats = check.acoustics(prefix, tail)
        assert stats["received_ms"] == stats["coverage_ms"] + 1600
        assert stats["resumed"] == (kind != "clean")
        assert stats["restart"] == (kind == "burst")
        if kind == "correction":
            i = gap * 16
            assert not tail[:i].any()
            np.testing.assert_array_equal(tail[i : i + len(region)], np.rint(region * gain))


def test_refuse_audio_that_would_hide_or_clip_a_continuation():
    with pytest.raises(ValueError):
        check.prefix_audio(tone(90))
    with pytest.raises(ValueError):
        check.prefix_audio(np.zeros(check.MAX_SAMPLES, dtype="<i2"))
    with pytest.raises(ValueError):
        check.first_region(tone(50))
    with pytest.raises(ValueError):
        list(check.suffixes(tone(61)))
    for pcm in (np.array([], dtype="<i2"), tone(5).astype("float32"), tone(5).reshape(2, -1)):
        with pytest.raises(ValueError):
            check.decode(Decoder(), pcm)


def test_record_both_mark_orderings_and_preexisting_quiet():
    # Three active frames from 110 to 130 ms trip the immediate mark.
    # The retrospective check uses the *third* most recent active frame.
    tail = np.concatenate([tone(10, 0), tone(3), tone(110, 0)])
    result = check.acoustics(tone(10), tail)
    assert result["resumed"] and not result["resumed_delayed"]
    assert not result["restart"] and result["active_after_ms"] == 30
    # Another 10 ms of quiet already in the prefix changes the actual gap.
    result = check.acoustics(np.concatenate([tone(10), tone(1, 0)]), tail)
    assert result["prefix_quiet_ms"] == 10
    assert result["resumed"] and result["resumed_delayed"] and result["restart"]


def test_prefix_gets_no_future_samples_and_each_full_decode_has_its_own_tail():
    model = Decoder()
    prior = check.prefix_audio(clean())
    region = check.first_region(correction())
    cache = {}
    trials = list(check.observe(model, prior, region, cache))
    assert len(trials) == 6 and len(model.seen) == 13
    np.testing.assert_array_equal(model.seen[0] * 32768, prior)
    for i, trial in enumerate(trials):
        full, tail = model.seen[1 + 2 * i : 3 + 2 * i]
        np.testing.assert_array_equal(full[: len(prior)] * 32768, prior)
        np.testing.assert_array_equal(full[len(prior) :], tail)
        assert trial["prior"]["pcm_sha256"] == hashlib.sha256(prior).hexdigest()
        assert trial["window"]["samples"] == len(full)
        assert trial["tail"]["samples"] == check.HORIZON
    # Share only identical, isolated tails. Read the new prefix and all
    # windows again, even when the isolated tail cache is entirely warm.
    list(check.observe(model, prior // 2, region, cache))
    assert len(model.seen) == 20


@pytest.mark.parametrize(
    "stamps,status",
    [
        (None, "missing"),
        ([], "missing"),
        ([0.1], "unaligned"),
        ([0.5, 0.1], "reversed"),
        ([0, 1.0], "outside_window"),
        ([0, 0], "all_zero"),
        ([None, 0.1], "malformed"),
        ([-0.2, 0.2], "outside_window"),
        ([0.2, float("nan")], "outside_window"),
        ([0.2, float("inf")], "outside_window"),
    ],
)
def test_invalid_or_unavailable_timestamps_never_suggest_a_word_ended(stamps, status):
    result = SimpleNamespace(tokens=["a", "b"], timestamps=stamps)
    evidence = check.timing(result, check.RATE)
    assert evidence["timing"] == status
    assert evidence["last_lexical_ms"] is evidence["last_token_ms"] is None


def test_timing_separates_punctuation_from_lexical_tokens_and_private_padding():
    raw = SimpleNamespace(tokens=["x", "▁2025", "?"], timestamps=[0, 0.4, 0.8])
    result = check.timing(raw, check.RATE)
    assert result["last_lexical_ms"] == 400
    assert result["last_token_ms"] == 800
    assert check.timing(raw, check.RATE // 2)["timing"] == "outside_window"
    array = SimpleNamespace(tokens=[b"start", b"end"], timestamps=np.array([0.0, 0.25]))
    assert check.timing(array, check.RATE)["last_lexical_ms"] == 250


def test_agreement_can_hide_a_correction_and_timing_or_tail_may_expose_it():
    trials = list(
        check.observe(Decoder(), check.prefix_audio(clean()), check.first_region(correction()), {})
    )
    trial = trials[2]
    r = check.score(trial, "Same words")
    assert r["same_words"] and r["same_with_tail_word"] and not r["same_with_late_token"]
    assert not r["same_without_lexical_warning"]
    trial["tail"]["text"] = ""
    trial["window"]["last_lexical_ms"] = trial["coverage_ms"]
    r = check.score(trial, "Different reference")
    assert r["same_words"] and r["same_with_late_token"] and not r["prefix_exact"]
    trial["window"].update(timing="missing", last_lexical_ms=None)
    r = check.score(trial, "Same words")
    assert r["same_without_timing"] and r["same_without_lexical_warning"]
    assert not r["same_without_any_warning"] and r["resumed"]
    trial["prior"]["text"] = trial["window"]["text"] = ""
    r = check.score(trial, "Same words")
    assert r["blank_prefix"] and r["blank_window"] and not r["same_words"]
    trial["prior"]["text"], trial["window"]["text"] = "-5", "5"
    assert not check.score(trial, "5")["same_words"]
    with pytest.raises(ValueError):
        check.score(dict(trial, received_ms=trial["received_ms"] + 1), "Same words")


def test_cross_model_evidence_is_paired_to_the_exact_pcm_and_earlier_reading():
    records = list(
        check.observe(Decoder(), check.prefix_audio(clean()), check.first_region(correction()), {})
    )
    sources = [("one", "test.flac")]
    rows = [
        dict(check.score(r, "Other reference"), model=model, group="one", file="test.flac")
        for model in check.MODELS
        for r in records
    ]
    check_rows = list(check.pair(rows, sources))
    assert all(r["cross_model_match"] and r["consensus_unchanged"] for r in check_rows)
    assert all(not r["consensus_unchanged_correct_prefix"] for r in check_rows)
    assert all(r["earlier_model"] != r["model"] for r in check_rows)
    # A missing reading must not become a favorable timing result. A
    # discrepant full reading defeats shared agreement in either direction.
    rows[0]["timing_available"] = False
    rows[2].update(same_words=False, window_text="Different")
    data = list(check.pair(rows, sources))
    assert data[0]["consensus_missing_timing"] and not data[0]["consensus_without_asr_warning"]
    assert not data[2]["consensus_unchanged"] and not data[8]["consensus_unchanged"]
    assert not data[2]["cross_model_match"] and data[8]["cross_model_match"]
    for invalid in (rows[:-1], [*rows, rows[0]]):
        with pytest.raises(ValueError):
            list(check.pair(invalid, sources))
    for field in ("window_sha256", "prefix_sha256", "prefix_text"):
        changed = [*rows[:-1], dict(rows[-1], **{field: "changed"})]
        with pytest.raises(ValueError):
            list(check.pair(changed, sources))


def test_offline_plan_keeps_two_models_and_all_paired_conditions(tmp_path, monkeypatch):
    from workers import check_speech

    # Avoid even reading the real corpus, engines or model files.
    monkeypatch.chdir(tmp_path)
    models = {}

    def fake_model(name, threads):
        assert threads == 1 and name not in models
        models[name] = Decoder()
        return models[name]

    def digest(path):
        if path.parent.name.startswith("parakeet-"):
            return check.VERSIONS[path.parent.name[-2:]][1][path.name]
        return "dummy"

    monkeypatch.setattr(check, "sha", digest)
    monkeypatch.setattr(check, "version", lambda p: "test")
    monkeypatch.setattr(check_speech, "decoder", fake_model)
    monkeypatch.setattr(
        check, "recording", lambda p: clean() if p.parent.name == "clean" else correction()
    )
    for group in check.GROUPS:
        directory = tmp_path / "runs/inputs" / group / "clean"
        directory.mkdir(parents=True)
        turns = [dict(file=f"{i:02d}.flac", text="Same words", end_ms=-1) for i in range(1, 11)]
        (directory / "input.json").write_text(json.dumps(dict(turns=turns)))
    out = tmp_path / "study"
    check.run(out)
    assert list(models) == ["v2", "v3"]
    assert len((out / "observed.jsonl").read_text().splitlines()) == 240
    with (out / "summary.csv").open() as f:
        summary = list(csv.DictReader(f))
    assert len(summary) == 12
    for r in summary:
        assert int(r["same_words"]) == int(r["n"]) == 20
        assert int(r["cross_model_match_on_correct_prefix"]) == 20
        assert int(r["consensus_unchanged_correct_prefix"]) == 20
        assert int(r["consensus_with_tail_word"]) == (20 if r["kind"] == "correction" else 0)
        assert int(r["same_with_tail_word"]) == (20 if r["kind"] == "correction" else 0)
        assert int(r["same_without_any_warning"]) == (20 if r["kind"] == "clean" else 0)
    with pytest.raises(FileExistsError):
        check.run(out)
