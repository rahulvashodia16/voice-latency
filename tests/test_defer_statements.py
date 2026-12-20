"""Sample-clock checks for optional local statement deferral."""

import io
from types import SimpleNamespace

import numpy as np
import pytest

from workers.recognize import WAIT_MS, recognize

SPEECH = np.tile(np.array([3000, -3000], dtype="<i2"), 256).tobytes()
QUIET = bytes(1024)


def events(pcm, *, text="That was my first point.", direct=False, **kwargs):
    raw = io.BytesIO(pcm)
    vad = SimpleNamespace(voice_confidence=lambda frame: float(frame == SPEECH))
    wait = kwargs.pop("wait", None)
    decode = kwargs.pop("decoder", lambda *_: text)
    return [
        (kind, value, raw.tell() // 1024)
        for kind, value in recognize(
            raw,
            None,
            vad,
            wait,
            WAIT_MS["medium"],
            decoder=decode,
            direct=lambda _: direct,
            **kwargs,
        )
    ]


@pytest.mark.parametrize(
    "text,direct,wait,preview,unchanged",
    [
        ("Where do we meet?", False, None, False, 8),
        ("Move the chair.", True, None, False, 8),
        ("", False, None, False, 18),
        ("An unpunctuated thought", False, None, False, 18),
        ("Wait.", False, None, False, 18),
        ("No way.", False, None, False, 18),
        ("A statement.", False, 176, False, 6),
        ("A statement.", False, 1120, False, 35),
        ("A statement.", False, None, True, 8),
    ],
)
def test_existing_permissions_do_not_change(text, direct, wait, preview, unchanged):
    args = dict(text=text, direct=direct, wait=wait, preview=preview)
    pcm = SPEECH * 33 + QUIET * 36
    original = events(pcm, **args)
    assert events(pcm, defer_statements=True, **args) == original
    assert original[-1] == ("end", text, 33 + unchanged)


@pytest.mark.parametrize("guarded", [False, True])
def test_wait_uses_only_received_samples_and_expires(guarded):
    pcm = SPEECH * 33 + QUIET * 22
    assert events(pcm)[-1] == ("end", "That was my first point.", 51)
    args = dict(defer_statements=True, guard_restarts=guarded)
    assert not any(kind == "end" for kind, *_ in events(pcm, **args))
    assert events(pcm + QUIET, **args)[-1] == ("end", "That was my first point.", 56)


@pytest.mark.parametrize("guarded", [False, True])
def test_resumption_withdraws_draft_and_keeps_context(guarded):
    windows = []

    def decode(_, audio):
        windows.append(len(audio))
        return "First part ends here." if len(windows) == 1 else "First part ends here. What comes next?"

    pcm = SPEECH * 33 + QUIET * 20 + SPEECH * 6 + QUIET * 8
    trace = events(pcm, decoder=decode, defer_statements=True, guard_restarts=guarded)
    assert [kind for kind, *_ in trace] == ["start", "draft", "syntax", "resume", "draft", "end"]
    assert trace[-1] == ("end", "First part ends here. What comes next?", 67)
    assert windows == [34, 60]


def test_short_vocalization_and_absent_grammar_keep_baseline():
    for count in (6, 31):
        pcm = SPEECH * count + QUIET * 25
        assert events(pcm, defer_statements=True) == events(pcm)
    pcm = SPEECH * 33 + QUIET * 25
    raw = io.BytesIO(pcm)
    vad = SimpleNamespace(voice_confidence=lambda frame: float(frame == SPEECH))
    trace = [
        (kind, raw.tell() // 1024)
        for kind, _ in recognize(
            raw, None, vad, None, decoder=lambda *_: "A complete thought.", defer_statements=True
        )
    ]
    assert trace[-1] == ("end", 51)
