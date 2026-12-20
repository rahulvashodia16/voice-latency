"""Retry only the current private snapshot, never the primary stream."""

import io
import json
import threading

import numpy as np
import pytest

from workers import recognize


@pytest.mark.parametrize(
    "raw,alt,expected",
    [
        ("A complete request.", "", [["partial", "A complete request.", 1600]]),
        ("  ", "Recovered.", [["redecode", True, 1600], ["partial", "Recovered.", 1600]]),
        ("", "", [["redecode", False, 1600]]),
    ],
)
def test_retry_preserves_original_pcm_and_clock(monkeypatch, raw, alt, expected):
    out = io.StringIO()
    samples = np.zeros(1600, dtype=np.float32)
    seen = []

    def stream(source, model, vad, wait, *, decoder, preview):
        yield "start", ""
        source.read(3200)
        decoder(model, [samples])

    def decode(model, audio):
        seen.append(np.concatenate(audio).copy())
        return raw if len(seen) == 1 else alt

    monkeypatch.setattr(recognize, "recognize", stream)
    monkeypatch.setattr(recognize, "transcribe", decode)
    recognize.private_preview(io.BytesIO(bytes(3200)), None, None, out, timed=True, retry_empty=True)
    assert list(map(json.loads, out.getvalue().splitlines())) == [["start", "", 0], *expected]
    assert np.count_nonzero(samples) == np.count_nonzero(seen[0]) == 0
    if raw.strip():
        assert len(seen) == 1
    else:
        assert len(seen) == 2 and np.any(seen[1])


@pytest.mark.parametrize("superseded", ["newer", "stale", "other_turn"])
def test_no_extra_decode_if_outdated(monkeypatch, superseded):
    first, allow = threading.Event(), threading.Event()
    calls = []
    out = io.StringIO()

    def stream(source, model, vad, wait, *, decoder, preview):
        yield "start", ""
        source.read(3200)
        decoder(model, [np.zeros(1600)])
        assert first.wait(2)
        if superseded == "newer":
            source.read(1600)
            decoder(model, [np.ones(2400)])
        elif superseded == "stale":
            source.read(14402)
        else:
            yield "start", ""
        allow.set()

    def decode(model, audio):
        calls.append(len(audio[0]))
        if len(calls) == 1:
            first.set()
            assert allow.wait(2)
            return ""
        return "More context."

    monkeypatch.setattr(recognize, "recognize", stream)
    monkeypatch.setattr(recognize, "transcribe", decode)
    recognize.private_preview(io.BytesIO(bytes(32000)), None, None, out, timed=True, retry_empty=True)
    assert calls == ([1600, 2400] if superseded == "newer" else [1600])
    assert "redecode" not in out.getvalue()


def test_mutually_exclusive():
    with pytest.raises(ValueError, match="one dither strategy"):
        recognize.private_preview(None, None, None, None, add_dither=True, retry_empty=True)
