"""Synthetic PCM, in-memory framing and test doubles only."""

import io
import random
from types import SimpleNamespace

import numpy as np
import pytest

from bench import preview_padding as study
from workers import recognize


class Model:
    def __init__(self, *answers):
        self.answers = iter(answers)
        self.seen = []

    def create_stream(self):
        def accept(rate, signal):
            assert rate == 16000
            self.seen.append(signal.copy())

        return SimpleNamespace(accept_waveform=accept)

    def decode_stream(self, stream):
        stream.result = SimpleNamespace(text=next(self.answers, " heard "))


@pytest.mark.parametrize("size", [512, 513])
def test_framing_consumes_one_recording_only(size):
    a, b = bytes(size * 2), b"ab" * 512
    pipe = io.BytesIO(study.frame(a) + study.frame(b))
    for signal in (a, b):
        stream = study.PCM(pipe)
        blocks = []
        while True:
            block = stream.read(1024)
            blocks.append(block)
            if len(block) < 1024:
                break
        assert b"".join(blocks) == signal
        assert stream.sample == len(signal) // 2
    assert not pipe.read()


def test_zero_pad_and_blank_retry_are_private_and_baseline_is_unchanged():
    original = np.arange(512, dtype=np.float32) / 32768
    audio = (original.copy(),)
    for pad in study.PADS:
        model = Model(" ", " recovered ")
        result = study.decode(model, audio, pad)
        assert result["retry"] and result["text"] == "recovered"
        assert result["elapsed_ns"] >= result["first_ns"] >= 0
        first, retry = model.seen
        assert len(first) == len(retry) == len(original) + pad * 16
        np.testing.assert_array_equal(first[:512], original)
        np.testing.assert_array_equal(retry[:512], recognize.dither_copy(audio)[0])
        assert not first[512:].any() and not retry[512:].any()
        if pad == 128:
            recognize.transcribe(model, audio)
            np.testing.assert_array_equal(first, model.seen[-1])
    np.testing.assert_array_equal(original, audio[0])
    model = Model(" first ", "ignored")
    result = study.decode(model, audio, 0)
    assert not result["retry"] and result["text"] == "first" and len(model.seen) == 1


def test_real_scheduler_shares_causal_snapshots_and_resets_after_split():
    class VAD:
        def voice_confidence(self, block):
            return float(any(block))

    voice = np.full(24 * 512, 7000, dtype="<i2").tobytes()
    pcm = bytes(12800) + voice + bytes(16000) + voice + bytes(32000)
    model = Model()
    report = study.capture(study.PCM(io.BytesIO(study.frame(pcm))), model, VAD(), random.Random(12))
    assert len(report["starts"]) == len(report["ends"]) == 2
    assert {w["segment"] for w in report["windows"]} == {1, 2}
    signals = iter(model.seen)
    permutations = set()
    for window in report["windows"]:
        sample, count = window["sample"], window["samples"]
        original = np.frombuffer(pcm, "<i2")[sample - count : sample].astype(np.float32) / 32768
        pads = tuple(r["pad_ms"] for r in window["results"])
        assert sorted(pads) == list(study.PADS)
        permutations.add(pads)
        for pad in pads:
            np.testing.assert_array_equal(next(signals), np.pad(original, (0, pad * 16)))
    assert len(permutations) > 1
    assert next(signals, None) is None


def test_posthoc_clocks_split_and_identity():
    def window(sample, text, segment=1):
        results = [dict(pad_ms=p, text=text, elapsed_ns=25_000_000, retry=False) for p in study.PADS]
        return dict(sample=study.LEAD + sample, segment=segment, results=results)

    observed = dict(
        starts=[1, study.LEAD + 17000],
        windows=[
            window(12800, "it’s Blue."),
            window(16000, "It's Blue?"),
            window(17600, "It's Blue!", 2),
            window(19200, "Green", 2),
            window(20800, "", 2),
        ],
    )
    rows = study.score(observed, "It's blue.", 1000, "It's Blue!")
    by_target = {r["target"]: r for r in rows if r["pad_ms"] == 128}
    words = by_target["words"]
    assert words["first_sample_ms"] == -200
    assert words["first_plus_ms"] == -175
    assert words["final"] == "Green" and words["final_word_errors"] == 2
    assert words["split"] and not words["final_exact"]
    assert by_target["identity"]["first_sample_ms"] == 0
    assert by_target["verbatim"]["first_sample_ms"] == 100
    missing = study.score(dict(starts=[], windows=[]), "Where now?", 1234)
    assert len(missing) == len(study.PADS)
    assert all(r["first_sample_ms"] is None and r["final_word_errors"] == 2 for r in missing)
    totals, paired = study.summarize([rows, missing])
    assert next(t for t in totals if t["target"] == "words")["n"] == 2
    negative = [r for r in paired if r["target"] == "words" and r["cutoff_ms"] == -200]
    assert {r["clock"]: r["hits"] for r in negative} == {"sample": 1, "plus": 0}


def test_historical_target_requires_unique_matching_audio_and_single_final():
    row = dict(
        system="regional-en",
        index=1,
        sha256="abc",
        source="x.flac",
        transcript="Blue!",
        events=[dict(event="EndOfTurn", text="Blue!")],
    )
    audio = [dict(file="x.flac", sha256="abc")]
    assert study.regional([row], audio) == ["Blue!"]
    for bad in (
        [],
        [row, row],
        [dict(row, sha256="def")],
        [dict(row, source="wrong")],
        [dict(row, events=[])],
        [dict(row, events=row["events"] * 2)],
    ):
        with pytest.raises(ValueError):
            study.regional(bad, audio)


def test_paired_gains_and_losses_include_misses_and_split_resets():
    def scores(winner):
        results = [
            dict(pad_ms=pad, retry=False, text="A" if pad == winner else "B", elapsed_ns=0)
            for pad in study.PADS
        ]
        window = dict(sample=study.LEAD + 16000, segment=1, results=results)
        return study.score(dict(starts=[1, study.LEAD + 17000], windows=[window]), "A", 1000)

    recordings = [scores(64), scores(128), scores(128), scores(None)]
    assert all(row["final"] == "" for rows in recordings for row in rows)
    totals, pairs = study.summarize(recordings)
    base = next(r for r in totals if r["pad_ms"] == 128)
    assert base["lost_after_hit"] == 2 and base["missed"] == 2 and base["no_final"] == 4
    row = next(r for r in pairs if r["pad_ms"] == 64 and r["cutoff_ms"] == 0 and r["clock"] == "sample")
    assert (row["gained"], row["lost"], row["both"], row["neither"]) == (1, 2, 0, 1)


def test_child_protocol_sends_no_labels_or_end_marks(monkeypatch, tmp_path):
    import hashlib
    import json
    import subprocess
    import sys

    # Exercise backpressure, framing and EOF in a real pipe, without importing
    # any model or VAD implementation. A label in the PCM stream breaks framing.
    child = """
import json, sys
from bench.preview_padding import PCM
print("{}", flush=True)
while sys.stdin.buffer.peek(1):
    raw = PCM(sys.stdin.buffer)
    while len(raw.read(1024)) == 1024:
        pass
    print(json.dumps(dict(windows=[], received=raw.sample, stream_sha256=raw.digest.hexdigest())), flush=True)
"""
    popen = subprocess.Popen

    def launch(command, **kwargs):
        assert command[-2:] == ["bench.preview_padding", "--worker"]
        assert all(k in ("PATH", "PYTHONNOUSERSITE") or k.endswith("THREADS") for k in kwargs["env"])
        return popen([sys.executable, "-B", "-c", child], **kwargs)

    monkeypatch.setattr(subprocess, "Popen", launch)
    streams = [bytes(1024 * 256), b"ab" * 130001]
    items = [dict(file="label", stream_sha256=hashlib.sha256(s).hexdigest()) for s in streams]
    study.collect(tmp_path, items, streams)
    records = list(map(json.loads, (tmp_path / "observed.jsonl").read_text().splitlines()))
    assert [r["received"] for r in records] == [len(s) // 2 for s in streams]
