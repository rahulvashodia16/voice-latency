"""Failures at the boundary between a generated opening and provider completion."""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import pytest_asyncio

from tests.test_voice_streams import Session
from workers.adaptive import Adaptive
from workers.voice_streams import ProviderFault

pytestmark = pytest.mark.asyncio
QUESTION = "Which stop and route should I use?"
OPENING = "Use the last stop."
FRAME = b"\x30\x04" * 480


@pytest_asyncio.fixture(params=["adaptive", "assisted"])
async def turn(request, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "fake")
    meter = MagicMock(admission=None)
    a = Adaptive(Session(), MagicMock(), {"cloud_strategy": request.param, "eagerness": "high"}, meter)
    a.playout = MagicMock()

    async def speech(text):
        yield FRAME

    a.speech = SimpleNamespace(spare=lambda: True, chunks=speech)
    try:
        await a.llm.connect()
        a.select(QUESTION)
        a.confirm()
        yield a
    finally:
        a.clear()
        await asyncio.gather(*tuple(a.tasks), return_exceptions=True)
        await a.llm.close()


async def prime(a):
    ws = a.llm.ws
    await ws.sent_count(1)
    key = ws.sent[0]["stream_id"]
    ws.put(dict(type="response.output_text.delta", delta=OPENING, stream_id=key))
    async with asyncio.timeout(1):
        while OPENING not in a.audio:
            await asyncio.sleep(0)
        await a.audio[OPENING].writer
        assert a.audio[OPENING].ready
    return key


async def fail(a, key, cause):
    if cause == "cancel":
        a.final.writer.cancel()
    elif cause == "disconnect":
        a.llm.ws.put(None)
    elif cause == "status":
        a.llm.ws.put(dict(type="response.completed", stream_id=key, response={"status": "incomplete"}))
    elif cause == "error":
        a.llm.ws.put(
            dict(type="response.completed", stream_id=key, response={"error": {"code": "failed"}})
        )
    else:
        a.llm.ws.put(dict(type="response.incomplete", stream_id=key, response={}))
    async with asyncio.timeout(1):
        await asyncio.gather(a.final.writer, return_exceptions=True)


@pytest.mark.parametrize("cause", ["cancel", "disconnect", "incomplete", "status", "error"])
@pytest.mark.parametrize("sent", ["private", "published", "audible"])
async def test_incomplete_model_output_fails_before_speech_or_memory(turn, cause, sent):
    a = turn
    key = await prime(a)
    reply = a.reply(QUESTION)
    if sent != "private":
        piece = await anext(reply)
        if sent == "audible":
            assert [block async for block in a.speak(piece)] == [FRAME]
    await fail(a, key, cause)
    if sent == "published":
        with pytest.raises(ProviderFault):
            await anext(a.speak(piece))
    with pytest.raises(ProviderFault):
        await anext(reply)
    if sent != "audible":
        a.playout.authorize.assert_not_called()
    assert not a.final.complete and not a.recovered
    a.remember(OPENING, False, generation=a.generation)
    assert a.history == [dict(role="user", content=QUESTION)]
    assert a.meter.reserve.call_count == 1


async def test_cancel_before_first_instruction_wakes_reply_consumer(turn):
    a = turn
    # Create another writer and cancel it before the event loop runs it.
    a.clear()
    a.select(QUESTION)
    a.confirm()
    a.final.writer.cancel()
    async with asyncio.timeout(0.3):
        with pytest.raises(ProviderFault):
            await anext(a.reply(QUESTION))
    assert not a.final.complete


async def test_successful_terminal_allows_streamed_opening_and_history(turn):
    a = turn
    key = await prime(a)
    reply = a.reply(QUESTION)
    piece = await anext(reply)
    assert [block async for block in a.speak(piece)] == [FRAME]
    assert not a.final.complete
    ws = a.llm.ws
    ws.put(dict(type="response.completed", stream_id=key, response=dict(status="completed")))
    assert not [more async for more in reply]
    a.remember(piece, False, generation=a.generation)
    assert a.history[-1] == dict(role="assistant", content=OPENING + " ")
    assert a.final.complete and not a.final.error


async def test_cancel_before_first_audio_instruction_wakes_speech_consumer(turn):
    a = turn
    # Cancel the actual private producer before the event loop can start it.
    a.speech.spare = lambda: False
    a.text_only = True
    opened = asyncio.Event()
    resume = asyncio.Event()

    async def never(text):
        opened.set()
        await resume.wait()
        yield FRAME

    a.speech.chunks = never
    ws = a.llm.ws
    await ws.sent_count(1)
    key = ws.sent[0]["stream_id"]
    ws.put(dict(type="response.output_text.delta", delta=OPENING, stream_id=key))
    ws.put(dict(type="response.completed", stream_id=key, response=dict(status="completed")))
    original = a.render

    def canceled(text, owner):
        output = original(text, owner)
        output.writer.cancel()
        return output

    a.render = canceled
    async with asyncio.timeout(0.5):
        piece = await anext(a.reply(QUESTION))
        with pytest.raises(ProviderFault):
            await anext(a.speak(piece))
    assert not opened.is_set()
    a.playout.authorize.assert_not_called()


@pytest.mark.parametrize("trigger", ["prestart", "handshake"])
async def test_abandoned_opening_cannot_spend_a_new_voice_reservation(turn, trigger):
    from workers.voice_output import Flash

    a = turn
    session = Session()
    a.speech = Flash(session, a.trace, a.meter)
    enter, allowed = asyncio.Event(), asyncio.Event()
    connect = session.ws_connect

    async def paused(*args, **kwargs):
        enter.set()
        await allowed.wait()
        return await connect(*args, **kwargs)

    if trigger == "handshake":
        session.ws_connect = paused
    try:
        ws = a.llm.ws
        await ws.sent_count(1)
        key = ws.sent[0]["stream_id"]
        ws.put(dict(type="response.output_text.delta", delta=OPENING, stream_id=key))
        async with asyncio.timeout(1):
            if trigger == "handshake":
                await enter.wait()
            ws.put(dict(type="response.incomplete", stream_id=key, response={}))
            await a.final.writer
            assert a.final.error
            allowed.set()
            for _ in range(10):
                await asyncio.sleep(0)
            assert a.meter.reserve.call_count == 1
            assert not any(s.sent for s in session.sockets)
    finally:
        allowed.set()
        await a.speech.close()


@pytest.mark.parametrize("terminal", ["response.failed", "response.incomplete", "response.cancelled"])
async def test_model_failure_after_release_during_first_sample_wait(turn, terminal):
    a = turn
    entered, allow = asyncio.Event(), asyncio.Event()

    async def speech(text):
        entered.set()
        await allow.wait()
        yield FRAME

    a.speech.chunks = speech
    ws = a.llm.ws
    await ws.sent_count(1)
    key = ws.sent[0]["stream_id"]
    ws.put(dict(type="response.output_text.delta", delta=OPENING, stream_id=key))
    async with asyncio.timeout(1):
        piece = await anext(a.reply(QUESTION))
        pending = asyncio.create_task(anext(a.speak(piece)))
        await entered.wait()
        ws.put(dict(type=terminal, stream_id=key, response={}))
        await a.final.writer
        allow.set()
        with pytest.raises(ProviderFault):
            await pending
    a.playout.authorize.assert_not_called()
