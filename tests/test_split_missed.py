"""Use real microphone and ordered input handling with the inert call harness."""

import asyncio

import pytest

from tests.test_missed import FRESH, OLD_REQUEST, QUESTION, QUIET, VOICE, call

pytestmark = pytest.mark.asyncio


async def select_split(
    c,
    *,
    first=OLD_REQUEST,
    second="A different place.",
    forced=False,
    mark=0.56,
    barged=False,
    extra=False,
    first_mark=0.24,
    quiet=65,
):
    a = c.agent
    a.input.event("StartOfTurn")
    assert await anext(c.flow) == ("start", "")
    await a.send(VOICE * 12 + QUIET * 8 + VOICE * 8)
    a.input.event("EndOfTurn", first, audio_window_end=first_mark)
    a.input.event("StartOfTurn", index=2)
    if extra:
        a.input.event("EndOfTurn", "Another request.", index=2, audio_window_end=0.4)
        a.input.event("StartOfTurn", index=3)
    index = 3 if extra else 2
    c.end = asyncio.create_task(anext(c.flow))
    async with asyncio.timeout(0.5):
        while a.turn != index or not a.active:
            await asyncio.sleep(0)
    assert a.carry and a.final is None
    a.barged = barged
    if forced:
        a.forced = True
        a.floor.mark()
    # A decoder update has its own coverage. It must not be inherited
    # by an end that lacks a window.
    a.input.event("Update", index=index, audio_window_end=0.56)
    a.input.event("EndOfTurn", second, index=index, audio_window_end=mark)
    await asyncio.sleep(0)
    assert a.selected and a.final is None
    await a.send(QUIET * 12 + VOICE * 4 + QUIET * quiet)
    assert a.floor.resumed and a.floor.last_restart == 810
    a.selected_at -= 3.1
    assert await asyncio.wait_for(c.end, 0.5) == ("end", "")
    assert a.final is a.selected is None
    assert not c.sent and not c.spoken and not c.frames


@pytest.mark.parametrize("forced", [False, True])
@pytest.mark.parametrize("strategy", ["assisted", "adaptive"])
async def test_verified_gap_after_split_gets_one_isolated_question(monkeypatch, strategy, forced):
    async with call(monkeypatch, strategy=strategy) as c:
        a = c.agent
        await select_split(c, forced=forced)
        assert a._gap_before == 1 and a._missed is not None
        kind, ticket = await asyncio.wait_for(anext(c.flow), 0.2)
        assert kind == "missed" and ticket.live()
        ticket.start()
        await c.idle()
        assert c.spoken == [(QUESTION, True)] and b"".join(c.frames) == FRESH
        assert len(c.sent) == 1 and "different place" not in str(c.sent) and "SECRET" not in str(c.sent)
        assert a.history == [{"role": "assistant", "content": "SECRET HISTORY"}]
        assert not a.drafts and not a.final and not a.carry
        assert not a.permission and not a.generation


@pytest.mark.parametrize(
    "params",
    [
        {"first": "Stop?"},
        {"second": "Please wait."},
        {"second": "No?"},
        {"first": "Mm-hm."},
        {"second": "Hmm?"},
        {"second": "Stop!"},
        {"first": "Please", "second": "stop?"},
        {"extra": True},
        {"quiet": 35},
        {"mark": None},
        {"mark": 0.0},
        {"mark": 0.24},
        {"mark": 0.23},
        {"first_mark": None},
        {"first_mark": -0.04},
        {"mark": 0.81},
        {"mark": 0.82},
        {"mark": 0.99},
        {"barged": True},
    ],
)
async def test_unsafe_or_uncertain_splits_stay_silent(monkeypatch, params):
    async with call(monkeypatch) as c:
        await select_split(c, **params)
        assert not c.agent._missed


async def test_no_opt_in_no_speech_or_marker(monkeypatch):
    async with call(monkeypatch, enabled=False) as c:
        await select_split(c)
        assert not c.agent._missed and c.agent._gap_before is None


async def test_activity_before_dispatch_withdraws_ticket(monkeypatch):
    async with call(monkeypatch) as c:
        await select_split(c)
        assert c.agent._missed
        c.agent.input.event("StartOfTurn", index=3)
        assert await asyncio.wait_for(anext(c.flow), 0.2) == ("start", "")
        await c.idle()
        assert not c.agent._missed and not c.sent and not c.frames
