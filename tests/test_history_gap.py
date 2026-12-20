"""Exercise both answer start paths and the actual acoustic abandonment logic."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from tests.test_missed import OLD_REQUEST, call
from workers.history_gap import GAP, context

MARKER = dict(role="system", content=GAP)
LATEST = "Which choice did I just make?"


def test_boundary_is_typed_and_external_to_history():
    history = [{"role": "user", "content": GAP}, {"role": "assistant", "content": "No."}]
    assert context(history) == history and context(history) is not history
    assert context(history, 1) == [history[0], MARKER, history[1]]
    assert context(history, 1, omit=True) == [MARKER, history[1]]
    assert len(history) == 2
    for i in (-1, 3):
        with pytest.raises(ValueError):
            context(history, i)


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("confirmed_only", [False, True])
async def test_after_a_missed_turn_every_start_gets_the_same_location_once(
    monkeypatch, enabled, confirmed_only
):
    async with call(monkeypatch, enabled=enabled) as c:
        a = c.agent
        prior = a.history.copy()
        await c.abandon()
        assert a.history == prior
        a.input.event("StartOfTurn", index=2)
        assert await anext(c.flow) == ("start", "")
        a.confirmed_only = confirmed_only
        a.generate = AsyncMock()
        a.input.event("EndOfTurn", LATEST, index=2)
        assert await asyncio.wait_for(anext(c.flow), 0.5) == ("end", LATEST)
        await c.idle()
        draft, history = a.generate.await_args.args
        assert draft is a.final
        assert history == prior + ([MARKER] if enabled else [])
        assert a.history == [*prior, dict(role="user", content=LATEST)]
        assert OLD_REQUEST not in str(history)
        assert not any(m["role"] == "system" for m in a.history)


@pytest.mark.asyncio
async def test_gap_follows_eviction_without_fabricating_a_reply(monkeypatch):
    async with call(monkeypatch) as c:
        a = c.agent
        await c.abandon()
        for n in range(23):
            a._append_history("user", str(n))
        assert len(a.history) == 24
        assert a.previous_messages()[1] == MARKER
        a._append_history("assistant", "Last.")
        assert a.previous_messages()[0] == MARKER
        assert not any("SECRET" in m["content"] for m in a.previous_messages())
        a._append_history("user", "Next.")
        assert a.previous_messages() == a.history and len(a.history) == 24


@pytest.mark.asyncio
async def test_stop_and_missing_pause_are_not_missed_corrections(monkeypatch):
    for args in (dict(words="Stop."), dict(quiet=0, resumed=False)):
        async with call(monkeypatch) as c:
            await c.abandon(**args)
            assert c.agent.previous_messages() == c.agent.history


@pytest.mark.asyncio
async def test_no_words_after_a_split_leaves_a_gap_without_speaking(monkeypatch):
    async with call(monkeypatch) as c:
        a = c.agent
        a.input.event("StartOfTurn")
        assert await anext(c.flow) == ("start", "")
        a.input.event("EndOfTurn", OLD_REQUEST, audio_window_end=1)
        a.input.event("StartOfTurn", index=2)
        a.input.event("Update", "Instead", index=2, audio_window_end=1.5)
        a.input.event("EndOfTurn", "...", index=2, audio_window_end=1.6)
        a.floor.total, a.floor.quiet = 4000, 2400
        assert await asyncio.wait_for(anext(c.flow), 0.5) == ("end", "")
        assert not c.sent and not c.spoken and not a._missed
        assert a.previous_messages() == [*a.history, MARKER]
        assert OLD_REQUEST not in str(a.history)
