"""A delayed local decode cannot stand in for the latest microphone samples."""

import asyncio
import json
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from bench import trial
from tests.test_voice_streams import Session
from workers.adaptive import Adaptive
from workers.common import LIVE_STRATEGIES
from workers.hybrid import HybridInput, HybridSpeech
from workers.voice_streams import ProviderFault

V2 = "parakeet-tdt-0.6b-v2-int8"


def agent(monkeypatch, strategy="hybrid-v2"):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    for key in ("DEEPGRAM_API_KEY", "ELEVENLABS_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    trace = MagicMock(turn=0, attempt=0, ended=False)
    return Adaptive(Session(), trace, dict(cloud_strategy=strategy, eagerness="high"), MagicMock(admission=None))


def test_strategy_uses_only_local_speech(monkeypatch):
    a = agent(monkeypatch)
    assert "hybrid-v2" in LIVE_STRATEGIES
    assert isinstance(a.input, HybridInput) and isinstance(a.speech, HybridSpeech)
    assert a.stt_model == V2 and not a.speech.standalone and not a.control
    assert a.input.mode == "primary-v2"
    b = agent(monkeypatch, "hybrid")
    assert b.input.mode == "preview" and b.stt_model == "parakeet-tdt-110m"


@pytest.mark.parametrize("name", ["hybrid-v2", "hybrid", "assisted", "local-voice"])
def test_model_archive_uses_the_recognizer_in_the_call(tmp_path, monkeypatch, name):
    monkeypatch.setattr(trial, "ROOT", tmp_path)
    for kind in ("parakeet", "parakeet-v2", "phonon"):
        path = tmp_path / ".local" / "models" / kind
        path.mkdir(parents=True)
        (path / "weights.bin").touch()
    result = trial.code_paths(dict(strategy=name, preview_asr="v2-retry" if name == "assisted" else None))
    expected = {"parakeet-v2" if name in {"hybrid-v2", "assisted"} else "parakeet"}
    if name != "assisted":
        expected.add("phonon")
    assert {p.parent.name for p in result} == expected


def feed(reader, *items):
    for record in items:
        reader.feed_data((json.dumps(record) + "\n").encode())


def fixture(a, monkeypatch):
    reader = asyncio.StreamReader()
    local = SimpleNamespace(ears=SimpleNamespace(stdout=reader), send=AsyncMock())
    ctx = MagicMock()
    ctx.__aenter__.return_value = local
    start = MagicMock(return_value=ctx)
    monkeypatch.setattr("workers.hybrid.local_audio", start)
    return reader, start, ctx


@pytest.mark.asyncio
async def test_timing_is_from_decoded_pcm_and_not_from_emission_or_dequeue(monkeypatch):
    a = agent(monkeypatch)
    reader, start, ctx = fixture(a, monkeypatch)
    await a.input.start()
    try:
        start.assert_called_once_with("primary-v2")
        await a.input.send(bytes(11264 * 2))
        feed(reader, ["start", "", 512, 512], ["partial", "How many", 4096, 4096],
             ["draft", "How many apples?", 5120, 5120], ["resume", "", 5632, 5632],
             ["retry", True, 8192, 9728], ["draft", "How many oranges?", 8192, 9728],
             ["end", "How many oranges?", 8192, 11264])
        async with asyncio.timeout(1):
            rows = [(await a.input.receive())[1] for _ in range(6)]
        assert [r["event"] for r in rows] == ["StartOfTurn", "Update", "EagerEndOfTurn",
                                             "TurnResumed", "EagerEndOfTurn", "EndOfTurn"]
        assert rows[-1]["audio_window_end"] == rows[-2]["audio_window_end"] == 0.512
        assert all(r["turn_index"] == 1 for r in rows)
        assert rows[-1]["transcript"] == "How many oranges?"
        a.trace.log.assert_any_call("recognition_retry", recovered=True)
        assert not a.input.failed
    finally:
        await a.input.close()
    ctx.__aexit__.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("broken", [
    ["start", "", 0, 512], ["start", "", 512, -512], ["start", "", 512, 1000],
    ["start", "", 512, 16384], ["start", "", 1024, 512], ["start", "", True, 512],
    ["start", "", 512, True], ["start", "", 512.0, 512], ["start", "", 512, 512.0],
    ["start", [], 512, 512], ["start", "bad", 512, 512], ["partial", "early", 512, 512],
    ["retry", 1, 512, 512], ["unknown", "", 512, 512], ["start", ""], ["end", "", 512, 512],
    ["draft", "x" * 4097, 512, 512],
])
async def test_bad_local_evidence_stops_the_reader(monkeypatch, broken):
    a = agent(monkeypatch)
    reader, _, _ = fixture(a, monkeypatch)
    await a.input.start()
    try:
        await a.input.send(bytes(16000 * 2))
        feed(reader, broken)
        with pytest.raises(ProviderFault):
            await asyncio.wait_for(a.input.receive(), 0.5)
        assert a.input.failed
    finally:
        await a.input.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("broken", [
    ["start", "", 2048, 2048], ["end", "late", 512, 512], ["partial", "late", 512, 1024],
    ["draft", "x" * 4097, 2048, 2048], ["retry", 1, 2048, 2048],
    ["end", 7, 2048, 2048], ["resume", "bad", 2048, 2048], ["partial", [], 2048, 2048],
    ["partial", "", 2048, 2048], ["end", "late", 2048, 2500],
])
async def test_invalid_or_reordered_packets_cannot_reactivate_the_turn(monkeypatch, broken):
    a = agent(monkeypatch)
    reader, _, _ = fixture(a, monkeypatch)
    await a.input.start()
    try:
        await a.input.send(bytes(6400))
        feed(reader, ["start", "", 1024, 1024])
        await asyncio.wait_for(a.input.receive(), 0.5)
        feed(reader, broken)
        with pytest.raises(ProviderFault):
            await asyncio.wait_for(a.input.receive(), 0.5)
        assert a.input.failed
    finally:
        await a.input.close()


@pytest.mark.asyncio
async def test_backlog_skips_optional_starts_but_preserves_the_final(monkeypatch):
    a = agent(monkeypatch)
    reader, _, _ = fixture(a, monkeypatch)
    await a.input.start()
    try:
        await a.input.send(bytes(32000))
        feed(reader, ["start", "", 1024, 1024], ["partial", "Who was", 4096, 4096],
             ["draft", "Who was there?", 6144, 6144], ["end", "Who was there?", 6144, 9728],
             ["start", "", 11264, 11264], ["partial", "Who was", 14848, 14848])
        async with asyncio.timeout(1):
            rows = [(await a.input.receive())[1] for _ in range(4)]
        assert [r["event"] for r in rows] == ["StartOfTurn", "EndOfTurn", "StartOfTurn", "Update"]
        assert [r["turn_index"] for r in rows] == [1, 1, 2, 2]
        assert rows[1]["audio_window_end"] == 0.384
        reader.feed_eof()
        with pytest.raises(ProviderFault):
            await asyncio.wait_for(a.input.receive(), 0.5)
        assert a.input.failed
    finally:
        await a.input.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("restart", [False, True])
async def test_sound_after_the_decoded_window_and_before_emission_vetoes_release(monkeypatch, restart):
    a = agent(monkeypatch)
    reader, _, _ = fixture(a, monkeypatch)
    await a.input.start()
    await a.llm.connect()
    events = a.events()
    pending = None
    try:
        await a.send(bytes(3200))
        feed(reader, ["start", "", 1024, 1024])
        assert await asyncio.wait_for(anext(events), 0.5) == ("start", "")
        voice = struct.pack("<hh", -2000, 2000) * 160
        await a.send(voice * 10 + bytes(640 * 8))
        if restart:
            await a.send(voice * 5)
        else:
            await a.send(bytes(640 * 5))
        await a.send(bytes(640 * 54))
        # First speech through 300 ms, second from 460 to 560 ms.
        # A delayed decode covered 320 ms and was emitted at 1152 ms.
        feed(reader, ["end", "How far is the station?", 5120, 18432])
        async with asyncio.timeout(1):
            pending = asyncio.create_task(anext(events))
            while not a.selected:
                if pending.done():
                    await pending
                await asyncio.sleep(0)
            assert a.decoded_ms == 320
            trigger, = [c for c in a.trace.log.call_args_list if c.args[0] == "transcription_trigger"]
            assert trigger.kwargs["covered_ms"] == 320
            assert trigger.kwargs["received_ms"] == 1640
            assert a.floor.resumed == restart
            if restart:
                assert not a._can_commit() and not a.permission and not a.history
            else:
                assert await pending == ("end", "How far is the station?")
                assert a.permission and len(a.history) == 1
    finally:
        if pending is not None:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        await events.aclose()
        a.clear()
        await asyncio.gather(*tuple(a.tasks), return_exceptions=True)
        await a.llm.close()
        await a.input.close()


@pytest.mark.asyncio
async def test_backlog_growing_while_the_sdk_is_busy_must_not_restart_a_draft(monkeypatch):
    a = agent(monkeypatch)
    reader, _, _ = fixture(a, monkeypatch)
    await a.input.start()
    try:
        await a.input.send(bytes(8000))
        feed(reader, ["start", "", 512, 512], ["partial", "Please tell me", 2048, 2048],
             ["draft", "Please tell me more.", 3072, 3072])
        async with asyncio.timeout(1):
            while a.input.inbox.qsize() != 3:
                await asyncio.sleep(0)
            await a.input.send(bytes(24000))
            feed(reader, ["resume", "", 12288, 12288],
                 ["end", "Please tell me more tomorrow.", 15360, 15872])
            names = [(await a.input.receive())[1]["event"] for _ in range(3)]
        assert names == ["StartOfTurn", "TurnResumed", "EndOfTurn"]
    finally:
        await a.input.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("tail", ["question", "statement", "soft", "retry", "silence", "resume", "veto"])
async def test_decoder_protocol_crosses_the_actual_input_queue(monkeypatch, tail):
    from tests.test_primary_v2 import QUIET, VOICE, block, run

    a = agent(monkeypatch)
    reader, _, _ = fixture(a, monkeypatch)
    warm = [QUIET] * 11
    voice = [VOICE] * 15 + [block(120) if tail == "soft" else VOICE]
    wait = [QUIET] * (7 if tail == "question" else 20)
    if tail == "resume":
        voice += [QUIET] * 4 + [VOICE] * 5
    if tail == "veto":
        wait = [QUIET] * 4 + [block(3000, 0.01)] * 2 + wait
    frames = warm + voice + wait

    def decode(_, samples):
        if tail == "silence" or (tail == "retry" and len(samples) != 1):
            return ""
        return "I like running." if tail == "statement" else "How much longer?"

    packets = run(frames, decode)
    await a.input.start()
    try:
        names, cursor = [], 0
        async with asyncio.timeout(1):
            for kind, value, covered, observed in packets:
                if observed != cursor:
                    await a.input.send(b"".join(pcm for pcm, _ in frames[cursor:observed]))
                    cursor = observed
                feed(reader, [kind, value, covered * 512, observed * 512])
                if kind == "retry":
                    continue
                source, row = await a.input.receive()
                assert round(16000 * row["audio_window_end"]) == covered * 512 and source == "primary"
                names.append(row["event"])
        assert names[0] == "StartOfTurn" and names[-1] == "EndOfTurn"
        assert ("TurnResumed" in names) == (tail == "resume")
        assert not a.input.failed
    finally:
        await a.input.close()

