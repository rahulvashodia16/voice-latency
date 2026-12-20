"""No physical mic or provider account is used by these tests."""

import asyncio
import hashlib
import io
import json
import tarfile
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest

from bench.device import score
from control import rooms
from scripts import models
from workers import recognize
from workers.common import instructions
from workers.local import DraftOrder, Phrases


@pytest.mark.asyncio
async def test_withdrawal_cannot_overtake_a_queued_transcript():
    order = DraftOrder()
    journal = []

    async def enqueue(text):
        journal.append(text)

    async def cancel():
        journal.append("withdrawn")

    async def revisions():
        await order.submit(enqueue, "first")
        await order.cancel(cancel)
        await order.submit(enqueue, "second")

    task = asyncio.create_task(revisions())
    async with asyncio.timeout(2):
        for i, (expected, ack) in enumerate(
            [("first", order.started), ("withdrawn", order.withdrawn), ("second", order.started)]
        ):
            while len(journal) <= i:
                await asyncio.sleep(0)
            assert journal[i:] == [expected] and not ack.is_set()
            ack.set()
        await task


@pytest.mark.asyncio
async def test_microphone_only_no_preset_history_or_provider_keys(monkeypatch, tmp_path):
    monkeypatch.setattr(rooms, "LOCAL", tmp_path)
    for key in rooms.KEYS:
        monkeypatch.setenv(key, "unused-in-local-calls")
    assert not set(rooms.child_env()).intersection(rooms.KEYS)
    with pytest.raises(ValueError):
        rooms.Lab(paid=True, interactive=True, local=True)
    lab = rooms.Lab(local=True, interactive=True)
    lab.url = "ws://127.0.0.1:1"
    provider = AsyncMock()
    monkeypatch.setattr(rooms, "check_voice_credit", provider)
    monkeypatch.setattr(lab, "_start_model", AsyncMock(return_value={"base_url": "http://127.0.0.1:2"}))
    try:
        for worker, mode, history in [
            ("livekit", "F", ""),
            ("pipecat", "A", ""),
            ("livekit_realtime", "live", ""),
            ("livekit", "live", "prior reply"),
        ]:
            with pytest.raises(ValueError):
                await lab.start(worker, mode, history)
        for name, w in lab.workers.items():
            w.boot, w.start = AsyncMock(), AsyncMock()
            info = await lab.start(name, "live")
            spec = w.start.await_args.args[0]
            assert info["seconds"] is None and spec["local"]
            assert not spec["history"] and not spec["notes"] and not spec["meter_speech"]
            assert lab.active_info["reserved_cents"] is None
            await lab.stop()
        provider.assert_not_awaited()
    finally:
        await lab.stop()
        lab.budget.close()


def test_no_fixture_or_expected_answer_in_prompt():
    prompt = instructions("local")
    assert "Thursday" not in prompt
    assert "Background" in instructions("local", "Unique detail")
    assert "Unique detail" not in prompt
    for path in (rooms.ROOT / "bench/callers").glob("*/input.json"):
        for item in json.loads(path.read_text())["turns"]:
            assert item["text"] not in prompt


@pytest.mark.asyncio
async def test_training_choice_only_applies_to_one_local_2b_session(tmp_path,monkeypatch):
    monkeypatch.setattr(rooms, "LOCAL", tmp_path)
    lab=rooms.Lab(local=True,interactive=True)
    lab.url="ws://127.0.0.1:1"
    worker=lab.workers["livekit"]
    worker.boot,worker.start=AsyncMock(),AsyncMock()
    model=AsyncMock(return_value={"base_url":"http://127.0.0.1:2"})
    monkeypatch.setattr(lab,"_start_model",model)
    try:
        assert lab.has_training_choice
        with pytest.raises(ValueError,match="Conversation training"):
            await lab.start("livekit","live",training="/tmp/file")
        await lab.start("livekit","live",training="conversation")
        assert model.await_args.kwargs.get("tuned") is True
        await lab.stop()
        await lab.start("livekit","live")
        assert not model.await_args.kwargs.get("tuned") and lab.adapter is None
        await lab.stop()
        lab.local_model=rooms.LARGER_MODEL
        assert not lab.has_training_choice
        with pytest.raises(ValueError):
            await lab.start("livekit","live",training="conversation")
    finally:
        await lab.stop()
        lab.budget.close()


def test_asr_resumption_discards_draft_and_never_publishes_partial(monkeypatch):
    tone = np.full(512, 6000, dtype="<i2").tobytes()
    silence = bytes(1024)
    audio = io.BytesIO(tone * 5 + silence * 3 + tone * 4 + silence * 10)
    vad = SimpleNamespace(voice_confidence=lambda data: float(data == tone))
    proposals = iter(["first", "first plus correction"])
    monkeypatch.setattr(recognize, "transcribe", lambda *_: next(proposals))
    assert list(recognize.recognize(audio, None, vad, 248)) == [
        ("start", ""),
        ("draft", "first"),
        ("resume", ""),
        ("draft", "first plus correction"),
        ("end", "first plus correction"),
    ]


def test_blank_transcript_can_be_retried_once_without_advancing_silence():
    tone = np.full(512, 6000, dtype="<i2").tobytes()
    raw = io.BytesIO(tone * 6 + bytes(1024) * 13)
    vad = SimpleNamespace(voice_confidence=lambda data: float(data == tone))
    tried = []

    def decode(_, audio):
        tried.append(np.concatenate(audio))
        return "is anyone there?" if len(tried) > 1 else ""

    log = [
        (event, text, (raw.tell() // 1024 - 6) * 32)
        for event, text in recognize.recognize(raw, None, vad, 248, decoder=decode, recover=True)
    ]
    assert log == [
        ("start", "", -160),
        ("retry", True, 96),
        ("draft", "is anyone there?", 96),
        ("end", "is anyone there?", 256),
    ]
    assert len(tried) == 2 and tried[0].shape == tried[1].shape
    assert np.array_equal(tried[1], recognize.dither(tried[0]))
    assert np.std(tried[1] - tried[0]) * 32768 == pytest.approx(8, abs=0.5)
    assert raw.getvalue() == tone * 6 + bytes(1024) * 13


@pytest.mark.parametrize("level,text,count", [(0, "", 0), (6000, "", 1), (6000, "something", 0)])
def test_recovery_never_rewrites_words_or_retries_an_empty_microphone(level, text, count):
    block = np.full(512, level, dtype="<i2").tobytes()
    raw = io.BytesIO(block * 5 + bytes(1024) * 10)
    vad = SimpleNamespace(voice_confidence=lambda data: float(raw.tell() <= 5 * 1024))
    log = list(recognize.recognize(raw, None, vad, 248, decoder=lambda *args: text, recover=True))
    assert sum(e == "retry" for e, _ in log) == count
    assert [t for e, t in log if e == "end"] == [text]


@pytest.mark.parametrize("level", ["high", "medium", "low"])
def test_quiet_requires_elapsed_samples_and_survives_background(monkeypatch, level):
    tone = np.full(512, 7000, dtype="<i2").tobytes()
    ambient = np.full(512, 320, dtype="<i2").tobytes()
    audio = io.BytesIO(tone * 8 + ambient * 32)
    vad = SimpleNamespace(voice_confidence=lambda data: float(data == tone))
    monkeypatch.setattr(recognize, "transcribe", lambda *_: "hello")
    wait = recognize.WAIT_MS[level]
    events = [
        (kind, (audio.tell() // 1024 - 8) * 32)
        for kind, _ in recognize.recognize(audio, None, vad, wait)
    ]
    assert [kind for kind, _ in events] == ["start", "draft", "end"]
    assert events[1][1] < wait <= events[2][1] < wait + 128


def test_phrase_stream_preserves_numbers_and_resets_between_turns():
    p = Phrases()
    words = ["It", " costs", " 3.", "75", " today.", " Tomorrow", " it", " changes."]
    pieces = [item for word in words for item in p.feed(word)]
    pieces.append(p.flush())
    assert " ".join(pieces) == "".join(words)
    assert p.first and p.flush() == ""


def test_tentative_soft_ending_must_be_decoded_again_before_adaptive_release(monkeypatch):
    tone = np.full(512, 6000, dtype="<i2").tobytes()
    soft = np.full(512, 400, dtype="<i2").tobytes()
    audio = io.BytesIO(tone * 13 + soft + bytes(1024 * 21))
    vad = SimpleNamespace(voice_confidence=lambda data: float(data != bytes(1024)))
    revisions = iter(["Is it full?", "Is it fully refundable?"])
    monkeypatch.setattr(recognize, "transcribe", lambda *_: next(revisions))
    assert list(recognize.recognize(audio, None, vad, None)) == [
        ("start", ""),
        ("draft", "Is it full?"),
        ("resume", ""),
        ("draft", "Is it fully refundable?"),
        ("end", "Is it fully refundable?"),
    ]


def test_timing_policy_does_not_match_any_topic():
    for wait in recognize.WAIT_MS.values():
        for words in ("An arbitrary statement.", "An arbitrary question?", ""):
            assert recognize.confirmation_delay(wait, words) == wait
    assert recognize.confirmation_delay(None, "How?") < recognize.confirmation_delay(
        None, "I want a pass."
    )


def test_pause_between_two_questions_discards_the_first_draft(monkeypatch):
    # A break inside a compound question is long enough to foil the fast option.
    tone = np.full(512, 7000, dtype="<i2").tobytes()
    silent = bytes(1024)
    stream = io.BytesIO(tone * 5 + silent * 7 + tone * 7 + silent * 10)
    vad = SimpleNamespace(voice_confidence=lambda data: float(data == tone))
    parts = iter(["Which day?", "Which day? And what time?"])
    monkeypatch.setattr(recognize, "transcribe", lambda *_: next(parts))
    events = list(recognize.recognize(stream, None, vad, None, recognize.WAIT_MS["medium"]))
    assert [k for k, _ in events] == ["start", "draft", "resume", "draft", "end"]
    assert events[-1][1] == "Which day? And what time?"


def test_resume_during_a_long_statement_pause(monkeypatch):
    tone = np.full(512, 7000, dtype="<i2").tobytes()
    silent = bytes(1024)
    stream = io.BytesIO(tone * 5 + silent * 16 + tone * 6 + silent * 20)
    vad = SimpleNamespace(voice_confidence=lambda data: float(data == tone))
    parts = iter(["Here is more.", "Here is more. Is that okay?"])
    monkeypatch.setattr(recognize, "transcribe", lambda *_: next(parts))
    events = list(recognize.recognize(stream, None, vad, None, recognize.WAIT_MS["medium"]))
    assert [k for k, _ in events] == ["start", "draft", "resume", "draft", "end"]


def test_scoring_counts_early_slow_boundary_and_missing_turns():
    rng = np.random.default_rng(1)
    clips = [rng.normal(0, 0.1, 4000) for _ in range(4)]
    pcm = np.zeros((64000, 2), dtype="<i2")
    offsets = [1600, 17600, 33600, 49600]
    for start, clip, gap in zip(offsets, clips, [-800, 3992, 4000, None], strict=True):
        pcm[start : start + 4000, 0] = np.rint(clip * 32767)
        if gap is not None:
            pcm[start + 4000 + gap : start + 4800 + gap, 1] = 1800
    turns = [{"end_ms": 500} for _ in clips]
    score(pcm, 8000, turns, clips, offsets)
    assert [t["ms"] for t in turns] == [-100, 499, 500, None]
    assert all(t["aligned"] for t in turns)
    score(pcm, 8000, turns, clips, offsets, gaps=[[2000, 128]])
    assert [t["aligned"] for t in turns] == [False, True, True, True]
    score(pcm, 8000, turns, clips[::-1], offsets)
    assert not any(t["aligned"] for t in turns)


def test_unverified_download_cannot_overwrite_model(tmp_path, monkeypatch):
    dest = tmp_path / "test.gguf"
    dest.write_bytes(b"existing")

    def download(command, **kwargs):
        dest.with_suffix(".gguf.part").write_bytes(b"damaged")

    monkeypatch.setattr(models.subprocess, "run", download)
    with pytest.raises(ValueError):
        models.fetch("https://example.invalid", dest, "0" * 64)
    assert dest.read_bytes() == b"existing"


def test_model_archive_relative_prefix_and_required_files(tmp_path, monkeypatch):
    data = b"vocabulary"
    archive = tmp_path / "test.tar.bz2"
    with tarfile.open(archive, "w:bz2") as tar:
        for name in ("tokens.txt", "../unexpected", "unused.txt"):
            item = tarfile.TarInfo(f"./{models.ARCHIVE}/{name}")
            item.size = len(data)
            tar.addfile(item, io.BytesIO(data))
    monkeypatch.setattr(models, "PARAKEET", {"tokens.txt": hashlib.sha256(data).hexdigest()})
    models.unpack_recognizer(archive, tmp_path / "model")
    assert (tmp_path / "model/tokens.txt").read_bytes() == data
    assert not (tmp_path / "unexpected").exists() and not (tmp_path / "model/unused.txt").exists()
    monkeypatch.setattr(models, "PARAKEET", {"encoder.onnx": ""})
    with pytest.raises(ValueError, match="Missing recognizer"):
        models.unpack_recognizer(archive, tmp_path / "model")
