"""Inject PCM16 through Flash, the real channel reader, release gate and history."""

import asyncio
import base64
from unittest.mock import MagicMock

import pytest
import pytest_asyncio

from tests.test_voice_streams import Session
from workers.adaptive import Adaptive
from workers.voice_streams import ProviderFault

pytestmark = pytest.mark.asyncio
ASK = "Which entrance should I use?"
WORDS = "Take the rear entrance."
FRAME = b"\x01\x07\x02\xf8" * 120  # One 10 ms PCM16 quantum.


@pytest_asyncio.fixture(params=[False, True])
async def turn(monkeypatch, request):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "synthetic")
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic")
    agent = Adaptive(
        Session(),
        MagicMock(),
        dict(cloud_strategy="assisted", eagerness="high", experiment={"recover_speech": request.param}),
        MagicMock(admission=None),
    )
    agent.playout = MagicMock()

    async def answer(*args, **kwargs):
        yield dict(type="response.output_text.delta", delta=WORDS)
        yield dict(type="response.completed", response={})

    agent.llm.request = answer
    await agent.speech.start()
    try:
        agent.select(ASK)
        agent.confirm()
        (piece,) = [part async for part in agent.reply(ASK)]
        ws = agent.speech.channel.ws
        await ws.sent_count(4)
        yield agent, piece, ws
    finally:
        agent.clear()
        await asyncio.gather(*tuple(agent.tasks), return_exceptions=True)
        await agent.speech.close()


def packet(ws, data=b"", *, final=False):
    ws.put(
        dict(
            contextId=ws.sent[0]["context_id"],
            audio=base64.b64encode(data).decode(),
            isFinal=final,
        )
    )


def remember(agent, piece):
    agent.remember(piece, False, generation=piece.generation)
    assert agent.history == [dict(role="user", content=ASK)]
    assert not agent.final.voiced
    assert agent.meter.reserve.call_count == 1 and not agent.recovered


@pytest.mark.parametrize("tail", [0, 1, 239])
@pytest.mark.parametrize("padding", [0, 2400])
async def test_short_final_never_releases_or_commits(turn, tail, padding):
    agent, piece, ws = turn
    packet(ws, bytes(2 * padding) + FRAME[: 2 * tail], final=True)
    parts = []
    error = None
    try:
        async for part in agent.speak(piece):
            parts.append(part)
    except ProviderFault as exc:
        error = exc
    remember(agent, piece)
    assert error and not parts and not agent.delivered
    agent.playout.authorize.assert_not_called()


@pytest.mark.parametrize("split", [1, 35, 239, 240])
async def test_split_frame_keeps_every_sample_and_does_not_wait_for_final(turn, split):
    agent, piece, ws = turn
    stream = agent.speak(piece)
    packet(ws, bytes(4800) + FRAME[: 2 * split])
    if split < 240:
        packet(ws, FRAME[2 * split :])
    async with asyncio.timeout(1):
        assert await anext(stream) == bytes(384) + FRAME
    assert not agent.final.voiced
    packet(ws, FRAME[:10], final=True)
    assert [block async for block in stream] == [FRAME[:10]]
    agent.remember(piece, False, generation=piece.generation)
    assert agent.final.voiced == 1 and agent.history[-1]["role"] == "assistant"
    agent.playout.authorize.assert_called_once()
    assert agent.meter.reserve.call_count == 1


async def test_no_terminal_on_canceled_writer_does_not_commit_after_initial_output(turn):
    agent, piece, ws = turn
    stream = agent.speak(piece)
    packet(ws, FRAME)
    assert await anext(stream) == FRAME
    writer = agent.audio[WORDS].writer
    writer.cancel()
    await asyncio.gather(writer, return_exceptions=True)
    assert writer.cancelled()
    assert not [part async for part in stream]
    remember(agent, piece)


@pytest.mark.parametrize("bad", [None, "error", "malformed"])
async def test_failed_tail_cannot_commit_partial_output_or_trigger_retry(turn, bad):
    agent, piece, ws = turn
    stream = agent.speak(piece)
    packet(ws, FRAME)
    assert await anext(stream) == FRAME
    if bad is None:
        ws.put(None)
    elif bad == "error":
        ws.put(dict(contextId=ws.sent[0]["context_id"], error="server_error"))
    else:
        packet(ws, b"x", final=True)
    with pytest.raises(ProviderFault):
        await anext(stream)
    remember(agent, piece)
    assert not [part async for part in agent.speak(piece)]


@pytest.mark.parametrize("last", ["disconnect", "odd", "error"])
async def test_interrupted_first_quantum_remains_private(turn, last):
    agent, piece, ws = turn
    packet(ws, FRAME[:2])
    packet(ws, FRAME[2:-2])
    if last == "disconnect":
        ws.put(None)
    elif last == "odd":
        packet(ws, b"x", final=True)
    else:
        ws.put(dict(contextId=ws.sent[0]["context_id"], error="server_error"))
    parts = []
    with pytest.raises(ProviderFault):
        async for part in agent.speak(piece):
            parts.append(part)
    remember(agent, piece)
    assert not parts and not agent.delivered
    agent.playout.authorize.assert_not_called()


@pytest.mark.parametrize("last", ["disconnect", "odd", "error"])
async def test_fault_already_observed_while_private_vetoes_first_release(turn, last):
    agent, piece, ws = turn
    packet(ws, FRAME)
    if last == "disconnect":
        ws.put(None)
    elif last == "odd":
        packet(ws, b"x", final=True)
    else:
        ws.put(dict(contextId=ws.sent[0]["context_id"], error="server_error"))
    audio = agent.audio[WORDS]
    await audio.writer
    assert audio.ready and audio.error
    parts = []
    with pytest.raises(ProviderFault):
        async for part in agent.speak(piece):
            parts.append(part)
    remember(agent, piece)
    assert not parts and not agent.delivered
    agent.playout.authorize.assert_not_called()
