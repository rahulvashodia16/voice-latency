"""Synthetic stream through the real worker, synthetic text and an inert sink."""

import asyncio
import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from tests.test_voice_streams import Session
from workers.adaptive import Adaptive
from workers.voice_streams import ProviderFault

QUESTION = "Which counter is open?"
TEXT = "The blue one."
OTHER = "The brown one."
FRAME = b"\x04\x03" * 480
POS = dict(output_index=1, content_index=0, item_id="m1")
REASONING = dict(type="reasoning", id="r1", summary=[])
MESSAGE = dict(type="message", id="m1", role="assistant", status="completed")


def part(text):
    return dict(type="output_text", text=text)


def final(text, **kw):
    return dict(MESSAGE, content=[part(text)], **kw)


def fixture(issue):
    response = dict(id="resp", status="completed", output=[REASONING, final(TEXT)])
    tail = []
    if issue == "substitute":
        response["output"][1] = final(OTHER)
    elif issue == "missing":
        response["output"][1] = final(TEXT + " Plus the green one.")
    elif issue == "duplicate":
        tail.append(dict(type="response.output_text.delta", delta=TEXT, **POS))
    elif issue == "only_done":
        tail.append(dict(type="response.output_text.done", text=OTHER, **POS))
        del response["output"]
    elif issue == "part":
        tail.append(dict(type="response.content_part.done", part=part(OTHER), **POS))
    elif issue == "item":
        tail.append(dict(type="response.output_item.done", item=final(OTHER), output_index=1))
    elif issue == "refusal":
        response["output"][1]["content"].append(dict(type="refusal", refusal="withheld"))
    elif issue == "refusal_event":
        tail.append(dict(type="response.refusal.delta", delta="withheld", **POS))
    elif issue == "mismatch_id":
        response["output"][1]["id"] = "m2"
    elif issue == "empty":
        response["output"] = []
    elif issue == "valid":
        tail.extend(
            [
                dict(type="response.output_text.done", text=TEXT, **POS),
                dict(type="response.content_part.done", part=part(TEXT), **POS),
                dict(type="response.output_item.done", item=final(TEXT), output_index=1),
            ]
        )
    else:
        raise AssertionError(issue)
    return [*tail, dict(type="response.completed", response=response)]


@pytest.mark.asyncio
@pytest.mark.parametrize("strategy", ["adaptive", "assisted"])
@pytest.mark.parametrize("stage", ["before_release", "released", "voiced"])
@pytest.mark.parametrize(
    "issue",
    [
        "substitute",
        "missing",
        "duplicate",
        "only_done",
        "part",
        "item",
        "refusal",
        "refusal_event",
        "mismatch_id",
        "empty",
        "valid",
    ],
)
async def test_response_consistency(strategy, stage, issue):
    meter = MagicMock(admission=None)
    with patch.dict(os.environ, {"OPENAI_API_KEY": "fake", "ELEVENLABS_API_KEY": "fake"}):
        a = Adaptive(Session(), MagicMock(), {"cloud_strategy": strategy, "eagerness": "high"}, meter)
    a.playout = MagicMock()

    async def speech(text):
        yield FRAME

    a.speech = SimpleNamespace(spare=lambda: True, chunks=speech)
    try:
        await a.llm.connect()
        a.select(QUESTION)
        a.confirm()
        ws = a.llm.ws
        await ws.sent_count(1)
        key = ws.sent[0]["stream_id"]
        ws.put(dict(type="response.output_text.delta", stream_id=key, delta=TEXT, **POS))
        reply = a.reply(QUESTION)
        pieces = []
        frames = []
        error = None
        async with asyncio.timeout(2):
            while TEXT not in a.audio:
                await asyncio.sleep(0)
                assert not a.final.error
            await a.audio[TEXT].writer
            if stage != "before_release":
                pieces.append(await anext(reply))
                if stage == "voiced":
                    frames.extend([b async for b in a.speak(pieces[0])])
                    assert frames == [FRAME]
            for e in fixture(issue):
                ws.put(dict(e, stream_id=key))
            await a.final.writer
            try:
                if stage == "released":
                    frames.extend([b async for b in a.speak(pieces[0])])
                async for p in reply:
                    pieces.append(p)
                    frames.extend([b async for b in a.speak(p)])
            except ProviderFault as exc:
                error = exc
        a.remember("".join(pieces), False, generation=a.generation)
        assert len(ws.sent) == meter.reserve.call_count == 1
        assert not a.recovered
        if issue == "valid":
            assert not error and frames == [FRAME] and a.final.complete
            assert a.history[-1] == {"role": "assistant", "content": TEXT + " "}
        else:
            assert len(a.history) == 1 and a.history[-1]["role"] == "user"
            assert error and not error.retryable and not a.final.complete
            if stage != "voiced":
                assert not frames
                a.playout.authorize.assert_not_called()
    finally:
        a.clear()
        await asyncio.gather(*tuple(a.tasks), return_exceptions=True)
        await a.llm.close()
