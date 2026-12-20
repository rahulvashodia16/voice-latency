"""Only synthetic traffic. No decoder, SDK or provider sockets."""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests.test_voice_streams import Session, Socket
from workers.adaptive import Adaptive
from workers.turn_policy import identity

pytestmark = pytest.mark.asyncio
MODES = ("assisted", "adaptive")
PREVIOUS = "Where is the ticket office?"
NEW = "What time does the next train leave?"
OPENING = "Beside the stairs."


@pytest.fixture(autouse=True)
def no_credentials(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test")


def primary(a, kind, text="", level=0.9):
    a.input.emit(
        dict(
            event=kind,
            transcript=text,
            end_of_turn_confidence=level,
            turn_index=1,
            audio_window_end=0.7 + a.input.offset_ms / 1000,
        )
    )


async def drain(a, event):
    async with asyncio.timeout(0.5):
        while not a.input.inbox.empty() or a.input._hints:
            if event.done():
                await event
            await asyncio.sleep(0)
        await asyncio.sleep(0)
    if event.done():
        await event


def preview(a, text):
    if a.strategy == "assisted":
        a.input.emit({"event": "partial", "transcript": text, "sample": 16000}, "local")
    else:
        a.input.emit({"event": "Update", "transcript": text}, "secondary")


@asynccontextmanager
async def call(strategy, *, join=False):
    trace = MagicMock(turn=0, attempt=0, ended=False)
    config = dict(cloud_strategy=strategy, eagerness="high", experiment={"join_previews": join})
    a = Adaptive(Session(), trace, config, MagicMock(admission=None))
    a.input.count = 32000
    a.floor.total = 1000
    a.input.preview_enabled = True
    await a.llm.connect()
    await a.speech.start()
    it = a.events()
    primary(a, "StartOfTurn")
    assert await anext(it) == ("start", "")
    pending = asyncio.create_task(anext(it))
    try:
        yield a, pending
    finally:
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
        await it.aclose()
        a.clear()
        await asyncio.gather(*tuple(a.tasks), return_exceptions=True)
        await a.llm.close()
        await a.speech.close()


def reservations(a):
    return [r.args[0] for r in a.meter.reserve.call_args_list]


async def complete_text(a, request=PREVIOUS):
    key = a.llm.ws.sent[-1]["stream_id"]
    a.llm.ws.put(dict(type="response.output_text.delta", stream_id=key, delta=OPENING))
    a.llm.ws.put(dict(type="response.completed", stream_id=key, response={}))
    await a.drafts[identity(request)].writer
    await asyncio.sleep(0)


async def assert_primary_works(a, event, text=NEW):
    a.floor.quiet = 1000
    primary(a, "EndOfTurn", text)
    assert await asyncio.wait_for(event, 0.5) == ("end", text)
    assert not a.input.failed
    assert a.history == [{"role": "user", "content": text}]


@pytest.mark.parametrize("withdrawal", ["Update", "TurnResumed"])
@pytest.mark.parametrize(
    ("strategy", "join"), [("assisted", False), ("assisted", True), ("adaptive", False)]
)
async def test_unsubmitted_primary_is_not_resurrected_by_private_text(strategy, withdrawal, join):
    async with call(strategy, join=join) as (a, event):
        a.llm.pending.update(dict.fromkeys(range(4)))
        try:
            primary(a, "EagerEndOfTurn", PREVIOUS)
            await drain(a, event)
            assert not a.drafts and not a.planner.spent
        finally:
            a.llm.pending.clear()
        primary(a, withdrawal)
        await drain(a, event)
        preview(a, "What")
        await drain(a, event)
        assert not a.llm.ws.sent and not reservations(a) and not a.planner.spent
        await assert_primary_works(a, event)


@pytest.mark.parametrize("strategy", MODES)
@pytest.mark.parametrize("withdrawal", ["Update", "TurnResumed"])
async def test_late_opening_does_not_use_old_readiness(strategy, withdrawal):
    async with call(strategy) as (a, event):
        primary(a, "EagerEndOfTurn", PREVIOUS)
        await a.llm.ws.sent_count(1)
        primary(a, withdrawal)
        await drain(a, event)
        await complete_text(a)
        assert reservations(a) == ["openai"] and not a.speech.channel.ws.sent and not a.planner.syntheses
        assert not a.selected and not a.history
        # The earlier text is still reusable on real, independent confirmation.
        primary(a, "Update", PREVIOUS)
        await drain(a, event)
        await a.speech.channel.ws.sent_count(4)
        assert reservations(a) == ["openai", "elevenlabs"]
        await assert_primary_works(a, event, PREVIOUS)


@pytest.mark.parametrize("strategy", MODES)
@pytest.mark.parametrize("event_name", ["Update", "TurnResumed"])
async def test_new_primary_words_with_the_revision_still_qualify(strategy, event_name):
    async with call(strategy) as (a, event):
        primary(a, "EagerEndOfTurn", PREVIOUS)
        await a.llm.ws.sent_count(1)
        primary(a, event_name, NEW)
        await drain(a, event)
        await a.llm.ws.sent_count(2)
        assert a.llm.ws.sent[-1]["input"][-1]["content"] == identity(NEW)
        assert not a.history and reservations(a) == ["openai", "openai"]
        await assert_primary_works(a, event)


@pytest.mark.parametrize(
    "bad",
    [
        ["partial", ["private"], 16000],
        ["partial", True, 16000],
        ["partial", {"value": "private"}, 16000],
        ["partial", PREVIOUS, 15999.5],
        ["partial", PREVIOUS, False],
        ["partial", PREVIOUS, -1],
        ["partial", PREVIOUS, float("inf")],
        ["partial", PREVIOUS, 10**500],
    ],
)
async def test_malformed_local_preview_cannot_take_down_primary_or_buy_an_answer(bad):
    async with call("assisted") as (a, event):
        if bad[-1] in (False, -1):
            a.input.count = 3200
        a.input.ears = SimpleNamespace(
            stdout=SimpleNamespace(readline=AsyncMock(side_effect=[json.dumps(bad), ""]))
        )
        a.input._retire_decoder = MagicMock()
        await a.input._listen()
        await drain(a, event)
        assert not a.llm.ws.sent and not reservations(a)
        assert not a.history and not a.input.failed
        await assert_primary_works(a, event)


@pytest.mark.parametrize(
    "extra",
    [
        dict(transcript=["private"]),
        dict(transcript=True),
        dict(end_of_turn_confidence="0.8"),
        dict(end_of_turn_confidence=42),
        dict(words=[dict(confidence="high")] * len(PREVIOUS.split())),
        dict(words=2),
        dict(end_of_turn_confidence=float("nan")),
    ],
)
async def test_malformed_secondary_cannot_take_down_primary_or_buy_an_answer(extra):
    async with call("adaptive") as (a, event):
        ws = Socket()
        ws.put({"event": "Update", "transcript": PREVIOUS, **extra})
        ws.put(None)
        await a.input._read(ws, secondary=True)
        await drain(a, event)
        assert not a.llm.ws.sent and not reservations(a)
        assert not a.history and not a.input.failed
        await assert_primary_works(a, event)


@pytest.mark.parametrize("strategy", MODES)
async def test_reread_after_withdrawal_needs_fresh_primary_readiness(strategy):
    async with call(strategy) as (a, event):
        primary(a, "EagerEndOfTurn", PREVIOUS)
        await a.llm.ws.sent_count(1)
        primary(a, "Update")
        primary(a, "Update", PREVIOUS, level=0.0)
        await drain(a, event)
        await complete_text(a)
        assert reservations(a) == ["openai"] and not a.speech.channel.ws.sent
        assert not a.history
        fresh = [c.kwargs for c in a.trace.log.call_args_list if c.args[0] == "primary_withdrawn"]
        assert len(fresh) == 1 and fresh[0]["reason"] == "Update" and "text" not in fresh[0]
        await assert_primary_works(a, event, PREVIOUS)


@pytest.mark.parametrize("strategy", MODES)
async def test_blank_does_not_erase_independent_preview_or_earlier_quota(strategy):
    async with call(strategy) as (a, event):
        primary(a, "EagerEndOfTurn", PREVIOUS)
        await a.llm.ws.sent_count(1)
        preview(a, PREVIOUS)
        await drain(a, event)
        primary(a, "Update")
        await drain(a, event)
        source = "local" if strategy == "assisted" else "secondary"
        assert a.planner.latest == {source: identity(PREVIOUS)}
        assert a.planner.spent == 1
        await complete_text(a)
        assert reservations(a) == ["openai"]
        await assert_primary_works(a, event, PREVIOUS)


@pytest.mark.parametrize("source", ["local", "secondary"])
async def test_valid_hint_remains_available_at_normal_preview_eof(source):
    async with call("assisted" if source == "local" else "adaptive") as (a, event):
        if source == "local":
            a.input.ears = SimpleNamespace(
                stdout=SimpleNamespace(
                    readline=AsyncMock(side_effect=[json.dumps(["partial", PREVIOUS, 16000]), ""])
                )
            )
            a.input._retire_decoder = MagicMock()
            await a.input._listen()
        else:
            ws = Socket()
            ws.put(dict(event="Update", transcript=PREVIOUS, words=None, end_of_turn_confidence=0.33))
            ws.put(None)
            await a.input._read(ws, secondary=True)
        await drain(a, event)
        assert a.planner.latest[source] == identity(PREVIOUS)
        assert reservations(a) == ["openai"]
        await assert_primary_works(a, event, PREVIOUS)
