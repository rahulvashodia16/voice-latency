"""Only generated, alternating PCM and synchronous stub decoders are used here."""

import io
import json
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from workers import recognize as worker
from workers.turn_policy import Floor


def block(level, confidence=0.9):
    return np.tile(np.array([level, -level], dtype="<i2"), 256).tobytes(), confidence


VOICE = block(3000)
QUIET = block(0, 0.01)
HALF = (VOICE[0][:512] + QUIET[0][:512], 0.9)


def run(frames, decode=lambda *_: "A?", tail=b""):
    raw = io.BytesIO(b"".join(frame for frame, _ in frames) + tail)
    expected = iter(frames)

    def confidence(block):
        frame, score = next(expected)
        assert block == frame
        return score

    vad = SimpleNamespace(voice_confidence=confidence)
    result = []
    for kind, value, covered, observed in worker.primary_v2(raw, None, vad, decoder=decode):
        assert type(covered) is type(observed) is int
        assert 0 < covered <= observed == raw.tell() // 2
        assert covered % 512 == observed % 512 == 0
        result.append((kind, value, covered // 512, observed // 512))
    assert next(expected, None) is None
    return result


@pytest.mark.parametrize("text,extra", [("A?", 5), ("A.", 17), ("A", 17)])
def test_real_pause_starts_with_16_ms_inside_the_decode_block(text, extra):
    frames = [QUIET] * 11 + [VOICE] * 5 + [HALF] + [QUIET] * extra
    assert run(frames, lambda *_: text) == [
        ("start", "", 12, 12),
        ("draft", text, 17, 17),
        ("end", text, 17, 17 + extra),
    ]


def test_partial_then_statement_pause_then_short_continuation_is_one_turn():
    frames = [VOICE] * 16 + [QUIET] * 8 + [VOICE] * 4 + [QUIET] * 6
    assert run(frames, lambda _, audio: "A." if len(audio) <= 24 else "A. B?") == [
        ("start", "", 1, 1),
        ("partial", "A.", 16, 16),
        ("draft", "A.", 17, 17),
        ("resume", "", 25, 25),
        ("partial", "A. B?", 28, 28),
        ("draft", "A. B?", 29, 29),
        ("end", "A. B?", 29, 34),
    ]


def test_guard_rejects_confident_silence_then_keeps_short_restart():
    frames = [VOICE] * 5 + [QUIET] * 6 + [block(10)] * 8 + [VOICE] + [QUIET] * 6
    assert run(frames)[-3:] == [
        ("start", "", 20, 20),
        ("draft", "A?", 21, 21),
        ("end", "A?", 21, 26),
    ]


def test_partial_and_soft_end_share_a_decode_but_a_real_pause_rechecks_identical_words():
    calls = []
    frames = [VOICE] * 15 + [block(120)] + [QUIET] * 6
    result = run(frames, lambda _, audio: calls.append(len(audio)) or "A?")
    assert calls == [16, 17]
    assert result[1:] == [
        ("partial", "A?", 16, 16),
        ("draft", "A?", 16, 16),
        ("end", "A?", 17, 22),
    ]


def test_retry_only_dithers_private_copy_after_quiet_and_keeps_original_cursor():
    windows = []

    def decode(_, audio):
        windows.append(tuple(audio))
        return "" if len(windows) == 1 else "B?"

    frames = [VOICE] * 5 + [QUIET] * 6
    assert run(frames, decode)[1:] == [
        ("retry", True, 6, 8),
        ("draft", "B?", 6, 8),
        ("end", "B?", 6, 11),
    ]
    clean, retry = windows
    original = np.frombuffer(VOICE[0] * 5 + QUIET[0], "<i2").astype(np.float32) / 32768
    np.testing.assert_array_equal(np.concatenate(clean), original)
    np.testing.assert_array_equal(np.concatenate(retry), worker.dither(original))


def test_early_continuation_cancels_blank_retry_and_preserves_new_pcm():
    windows = []
    frames = [VOICE] * 5 + [QUIET] * 2 + [VOICE] * 3 + [QUIET] * 6

    def decode(_, audio):
        windows.append(np.concatenate(audio))
        return "" if len(windows) == 1 else "B?"

    result = run(frames, decode)
    assert result[1:] == [("draft", "B?", 11, 11), ("end", "B?", 11, 16)]
    original = np.frombuffer(b"".join(f for f, _ in frames[:11]), "<i2")
    assert len(windows) == 2
    np.testing.assert_array_equal(windows[-1], original.astype(np.float32) / 32768)


def test_incomplete_block_at_eof_cannot_confirm_an_endpoint():
    assert run([VOICE] * 5 + [QUIET] * 5, tail=bytes(1023)) == [
        ("start", "", 1, 1),
        ("draft", "A?", 6, 6),
    ]


@pytest.mark.parametrize("gap", [4, 8])
def test_late_event_never_covers_speech_the_decoder_did_not_see(gap):
    # A low-confidence continuation can land either inside the recognizer's
    # pause or in the worker's backlog. The microphone has already heard it.
    frames = [VOICE] * 5 + [QUIET] * gap + [block(3000, 0.01)] * 2 + [QUIET] * 10
    floor = Floor()
    samples = memoryview(b"".join(f for f, _ in frames)).cast("h")
    for i in range(0, len(samples) - 159, 160):
        floor.push(samples[i:i + 160], active=True)
    kind, _, covered, observed = run(frames)[-1]
    assert (kind, covered, observed) == ("end", 6, 11)
    assert covered * 32 < floor.last_restart < floor.total
    floor.mark(covered * 32)
    assert floor.resumed
    floor.mark(observed * 32 if gap == 4 else floor.total)
    assert not floor.resumed  # Demonstrates the failure if either later clock were used.


@pytest.mark.parametrize("suffix,expected", [("B?", "A. B?"), ("", "")])
def test_bounded_context_keeps_valid_suffix_and_cannot_reissue_an_old_prefix(suffix, expected):
    lengths = []

    def decode(_, audio):
        lengths.append(len(audio))
        return "A." if len(audio) >= 16 else suffix

    result = run([VOICE] * 630 + [QUIET] * 18, decode)
    assert max(lengths) == 625
    assert result[-1] == ("end", expected, 631, 636 if suffix else 648)


def test_primary_cli_selects_v2_and_preserves_the_ready_handshake(monkeypatch, capsys):
    rates, models = [], []
    vad = SimpleNamespace(set_sample_rate=rates.append, voice_confidence=lambda f: float(f == VOICE[0]))
    monkeypatch.setitem(sys.modules, "pipecat.audio.vad.silero", SimpleNamespace(SileroVADAnalyzer=lambda: vad))
    monkeypatch.setitem(sys.modules, "workers.check_speech", SimpleNamespace(decoder=models.append))
    monkeypatch.setattr(sys, "argv", ["workers.recognize", "primary-v2"])
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(VOICE[0] * 5 + QUIET[0] * 6)))
    monkeypatch.setattr(worker, "transcribe", lambda *_: "A?")
    worker.main()
    ready, *lines = capsys.readouterr().out.splitlines()
    assert ready == "ready" and rates == [16000] and models == ["v2"]
    assert [json.loads(line) for line in lines] == [
        ["start", "", 512, 512],
        ["draft", "A?", 3072, 3072],
        ["end", "A?", 3072, 5632],
    ]


@pytest.mark.parametrize("voiced,retries", [(2, []), (5, [("retry", False, 6, 8)])])
def test_blank_end_is_preserved_and_retry_requires_enough_signal(voiced, retries):
    calls = []
    result = run([VOICE] * voiced + [QUIET] * 18, lambda *_: calls.append(1) or "")
    assert result == [
        ("start", "", 1, 1),
        *retries,
        ("end", "", voiced + 1, voiced + 18),
    ]
    assert len(calls) == 1 + len(retries)
