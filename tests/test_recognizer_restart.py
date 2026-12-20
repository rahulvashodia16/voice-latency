"""Causal stream regressions. Every frame is exactly 32 ms at 16 kHz."""

import io
import math

import numpy as np
import pytest

from workers.recognize import WAIT_MS, recognize


def frame(*levels):
    assert len(levels) in (1, 4)
    return np.repeat(np.asarray(levels, dtype="<i2"), 512 // len(levels)).tobytes()


VOICE = (frame(6000), 0.9)
GAP = (frame(0), 0.01)
TAIL = (frame(10), 0.95)
QUESTION = [VOICE] * 6 + [GAP] * 8
FAST_END = [("start", 1), ("draft", 7), ("end", 14)]


def stream(blocks, *, guarded=True, decoder=None, wait=None, direct=None):
    mic = io.BytesIO(b"".join(x for x, _ in blocks))

    class VAD:
        seen = 0

        def voice_confidence(self, received):
            sample, confidence = blocks[self.seen]
            self.seen += 1
            assert received == sample
            return confidence

    vad = VAD()
    kwargs = {"guard_restarts": True} if guarded else {}
    trace = [
        (event, mic.tell() // 1024)
        for event, _ in recognize(
            mic,
            None,
            vad,
            wait,
            WAIT_MS["medium"],
            direct=direct,
            decoder=decoder or (lambda *_: "Are you there?"),
            **kwargs,
        )
    ]
    assert vad.seen == len(blocks)
    return trace


@pytest.mark.parametrize("noise", [0, 1, 14, 81])
def test_confident_but_quiet_tail_cannot_interrupt_or_invoke_decoder(noise):
    frames = QUESTION + [(frame(noise), 0.99)] * 23 + [GAP] * 14
    assert stream(frames, guarded=False)[:4] == [*FAST_END, ("start", 15)]
    snapshots = []

    def decode(_, audio):
        snapshots.append(len(audio))
        return "Ready?"

    assert stream(frames, decoder=decode) == FAST_END
    assert snapshots == [7]


@pytest.mark.parametrize("tail_length", [0, 1, 4, 27])
def test_first_audible_correction_interrupts_even_without_a_vad_dip(tail_length):
    offset = len(QUESTION) + tail_length
    frames = QUESTION + [TAIL] * tail_length + QUESTION
    assert stream(frames) == [*FAST_END, *((name, i + offset) for name, i in FAST_END)]


def test_delayed_vad_keeps_brief_correction_and_raw_preroll_once():
    # Confidence arrives in the block *after* the only audible 8 ms slice.
    onset = (frame(0, 0, 0, 1800), 0.08)
    blocks = QUESTION + [TAIL] * 12 + [onset, TAIL] + [GAP] * 10
    windows = []

    def decode(_, audio):
        windows.append(np.concatenate(audio))
        return "Yes?"

    trace = stream(blocks, decoder=decode)
    assert trace == [*FAST_END, ("start", 28), ("draft", 28), ("end", 35)]
    expected = np.frombuffer(b"".join(b for b, _ in blocks[18:28]), "<i2")
    np.testing.assert_array_equal(windows[1], expected.astype(np.float32) / 32768)


def test_noise_without_coincident_confidence_expires():
    frames = QUESTION + [(frame(1500), 0.03), GAP, TAIL] + [GAP] * 15
    assert stream(frames) == FAST_END


def test_post_final_evidence_uses_the_pause_detector_ambient_floor():
    # A stationary background exceeds the digital minimum but is below the
    # learned threshold. Preserve the first high-confidence onset above it.
    room = frame(320)
    blocks = [(room, 0.01)] * 64 + QUESTION + [(room, 0.92)] * 6 + QUESTION
    assert [i for k, i in stream(blocks) if k == "start"] == [65, 85]


def test_unchanged_first_onset_and_pause_resumption():
    frames = [TAIL] + [VOICE] * 6 + [GAP] * 7 + QUESTION
    assert (
        stream(frames)
        == stream(frames, guarded=False)
        == [
            ("start", 1),
            ("draft", 1),
            ("resume", 2),
            ("draft", 8),
            ("resume", 15),
            ("draft", 21),
            ("end", 28),
        ]
    )


def test_direct_command_keeps_its_grammar_and_confirmation_time():
    calls = []
    trace = stream(
        QUESTION + [TAIL] * 6,
        decoder=lambda *_: "Switch the lamps off.",
        direct=lambda text: calls.append(text) or True,
    )
    assert trace == [("start", 1), ("draft", 7), ("syntax", 9), ("end", 14)]
    assert calls == ["Switch the lamps off."]


@pytest.mark.parametrize("wait", [None, *WAIT_MS.values()])
def test_default_policy_is_unmodified_and_guard_applies_only_after_words(wait):
    quiet_frames = math.ceil((WAIT_MS["medium"] if wait is None else wait) / 32)
    frames = [VOICE] * 6 + [GAP] * quiet_frames + [TAIL]
    assert ("start", len(frames)) in stream(frames, guarded=False, wait=wait)
    assert stream(frames, wait=wait)[-1] == ("end", len(frames) - 1)
    # Blank ends never commit an answer. Keep their historical subsequent onset.
    blank = [VOICE] * 6 + [GAP] * 20 + [TAIL]
    assert stream(blank, wait=wait, decoder=lambda *_: "")[-1] == ("start", len(blank))


def oscillation(amplitude):
    return np.tile(np.array([amplitude, -amplitude], dtype="<i2"), 256).tobytes()


def test_quiet_correction_is_supported_by_acoustic_rise_below_absolute_threshold():
    # No 8 ms subframe clears 0.0025. Distinct low-level PCM can still barge in.
    weak = (oscillation(50), 0.85)
    assert stream(QUESTION + [weak] * 2) == [*FAST_END, ("start", 16), ("draft", 16)]
    lead_in = (oscillation(38), 0.27)
    assert stream(QUESTION + [lead_in, weak]) == stream(QUESTION + [lead_in, weak], guarded=False)


def test_sustained_weak_energy_must_be_new():
    faint = oscillation(50)
    frames = [VOICE] * 6 + [(faint, 0.01)] * 8 + [(faint, 0.97)] * 7
    assert stream(frames) == FAST_END


def test_missing_or_stale_evidence_does_not_authorize_a_quiet_restart():
    weak = (oscillation(50), 0.35)
    assert stream(QUESTION + [weak, GAP, weak, TAIL]) == FAST_END
    assert stream(QUESTION + [weak] * 2 + [GAP] * 2 + [TAIL]) == FAST_END
    rng = np.random.default_rng(173)
    tiny = [(rng.normal(0, 8, 512).astype("<i2").tobytes(), 0.8) for _ in range(12)]
    assert stream(QUESTION + tiny) == FAST_END


def test_stationary_background_after_a_change_of_room_is_not_new_speech():
    rng = np.random.default_rng(71)
    room = [
        (rng.normal(0, 320, 512).astype("<i2").tobytes(), 0.01 if i < 64 else 0.96) for i in range(72)
    ]
    assert stream(QUESTION + room) == FAST_END


def test_a_guarded_onset_does_not_reuse_preceding_audio():
    # First new frame has just a single above-threshold slice. All old energy
    # and drafts from the previous turn must be absent from the decode window.
    fresh = frame(0, 0, 0, 900)
    seen = []

    def decode(_, audio):
        seen.append(np.concatenate(audio))
        return "Any update?"

    frames = QUESTION + [(fresh, 0.8)] + [GAP] * 9
    assert stream(frames, decoder=decode) == [
        *FAST_END,
        ("start", 15),
        ("draft", 16),
        ("end", 23),
    ]
    expected = np.frombuffer(fresh + GAP[0], "<i2").astype(np.float32) / 32768
    np.testing.assert_array_equal(seen[1], expected)


@pytest.mark.parametrize(
    "mode,wait,delay,syntax,guarded",
    [
        ("low", 640, 176, False, False),
        ("medium", 248, 176, False, False),
        ("high", 176, 176, False, False),
        ("adaptive", None, 176, False, False),
        ("balanced", None, 248, False, False),
        ("preview", None, 176, False, False),
        ("direct", None, 248, True, False),
        ("direct-guarded", None, 248, True, True),
    ],
)
def test_restart_guard_is_separate_and_keeps_direct_grammar(
    monkeypatch, mode, wait, delay, syntax, guarded
):
    import sys
    from contextlib import nullcontext
    from types import SimpleNamespace

    from workers import recognize as worker

    grammar = object()
    observed = []
    vad = SimpleNamespace(set_sample_rate=lambda _: None)

    def listen(raw, model, detector, policy, question_ms, **kwargs):
        observed.append((detector, policy, question_ms, kwargs))
        return iter(())

    monkeypatch.setattr(sys, "argv", ["workers.recognize", mode])
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO()))
    monkeypatch.setitem(
        sys.modules, "pipecat.audio.vad.silero", SimpleNamespace(SileroVADAnalyzer=lambda: vad)
    )
    monkeypatch.setitem(
        sys.modules, "workers.grammar", SimpleNamespace(DirectRequest=lambda: nullcontext(grammar))
    )
    monkeypatch.setattr(worker, "make_recognizer", object)
    monkeypatch.setattr(worker, "recognize", listen)
    worker.main()
    assert observed == [
        (
            vad,
            wait,
            delay,
            dict(
                recover=True,
                direct=grammar if syntax else None,
                preview=mode == "preview",
                guard_restarts=guarded,
                defer_statements=guarded,
            ),
        )
    ]
