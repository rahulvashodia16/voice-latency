"""Withdrawals while private work is still waiting to reserve credit."""

import asyncio

import pytest

from tests.test_preview_revision import (
    MODES,
    NEW,
    OPENING,
    PREVIOUS,
    assert_primary_works,
    call,
    complete_text,
    drain,
    preview,
    primary,
    reservations,
)
from workers.turn_policy import identity

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def no_credentials(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "fake")


@pytest.mark.parametrize("strategy", MODES)
@pytest.mark.parametrize("withdrawal", ["Update", "TurnResumed"])
@pytest.mark.parametrize("reason", ["question", "ambiguous"])
async def test_blank_while_text_lock_held(strategy, withdrawal, reason):
    request = PREVIOUS if reason == "question" else "Tell me about the building."
    async with call(strategy) as (a, event):
        async with a.llm.lock:
            primary(a, "EagerEndOfTurn", request)
            await drain(a, event)
            draft = a.drafts[identity(request)]
            assert draft.writer and not draft.writer.done()
            assert bool(draft.intent) == (reason == "ambiguous")
            assert a.planner.spent == 1 and not reservations(a)
            primary(a, withdrawal)
            await drain(a, event)
        await drain(a, event)
        assert not reservations(a) and not a.llm.ws.sent
        assert a.planner.spent == a.intent_count == 0
        assert not a.drafts and not a.history
        primary(a, "Update", request)
        await drain(a, event)
        await a.llm.ws.sent_count(1 if reason == "question" else 2)
        assert reservations(a) == ["openai"] * (1 if reason == "question" else 2)
        assert a.drafts[identity(request)] is not draft
        await assert_primary_works(a, event, request)


@pytest.mark.parametrize("strategy", MODES)
@pytest.mark.parametrize("withdrawal", ["Update", "TurnResumed"])
@pytest.mark.parametrize("same", [True, False])
async def test_blank_while_voice_lock_held(strategy, withdrawal, same):
    async with call(strategy) as (a, event):
        primary(a, "EagerEndOfTurn", PREVIOUS)
        await a.llm.ws.sent_count(1)
        channel = a.speech.channel
        async with channel.lock:
            await complete_text(a)
            assert OPENING in a.audio and a.planner.syntheses == 1
            assert not a.audio[OPENING].writer.done()
            assert reservations(a) == ["openai"]
            primary(a, withdrawal)
            await drain(a, event)
        await drain(a, event)
        assert not channel.ws.sent and reservations(a) == ["openai"]
        assert a.planner.spent == 1 and a.planner.syntheses == 0 and not a.audio
        revised = PREVIOUS if same else NEW
        primary(a, "Update", revised)
        await drain(a, event)
        if not same:
            await a.llm.ws.sent_count(2)
            await complete_text(a, revised)
        await channel.ws.sent_count(4)
        assert reservations(a) == ["openai"] * (1 if same else 2) + ["elevenlabs"]
        await assert_primary_works(a, event, revised)


@pytest.mark.parametrize("strategy", MODES)
@pytest.mark.parametrize("withdrawal", ["Update", "TurnResumed"])
async def test_paid_speech_is_retained_privately_and_never_recharged(strategy, withdrawal):
    async with call(strategy) as (a, event):
        primary(a, "EagerEndOfTurn", PREVIOUS)
        await a.llm.ws.sent_count(1)
        await complete_text(a)
        channel = a.speech.channel
        await channel.ws.sent_count(4)
        audio = a.audio[OPENING]
        primary(a, withdrawal)
        await drain(a, event)
        assert a.audio[OPENING] is audio and a.planner.syntheses == 1
        assert not a.selected and not a.history
        primary(a, "Update", PREVIOUS)
        await drain(a, event)
        await assert_primary_works(a, event, PREVIOUS)
        assert a.audio[OPENING] is audio and len(channel.ws.sent) == 4
        assert reservations(a) == ["openai", "elevenlabs"]


@pytest.mark.parametrize("strategy", MODES)
async def test_a_blank_does_not_cancel_a_legitimate_preview_writing_request(strategy):
    async with call(strategy) as (a, event):
        async with a.llm.lock:
            primary(a, "EagerEndOfTurn", PREVIOUS)
            await drain(a, event)
            preview(a, PREVIOUS)
            await drain(a, event)
            primary(a, "Update")
            await drain(a, event)
        await a.llm.ws.sent_count(1)
        assert reservations(a) == ["openai"] and a.planner.spent == 1
        await assert_primary_works(a, event, PREVIOUS)


@pytest.mark.parametrize("strategy", MODES)
@pytest.mark.parametrize("same", [True, False])
async def test_resumption_with_words_preserves_only_the_matching_pending_key(strategy, same):
    async with call(strategy) as (a, event):
        current = PREVIOUS if same else NEW
        async with a.llm.lock:
            primary(a, "EagerEndOfTurn", PREVIOUS)
            await drain(a, event)
            old = a.drafts[identity(PREVIOUS)]
            primary(a, "TurnResumed", current)
            await drain(a, event)
        await a.llm.ws.sent_count(1)
        await drain(a, event)
        assert [m["input"][-1]["content"] for m in a.llm.ws.sent] == [identity(current)]
        assert a.planner.spent == 1 and reservations(a) == ["openai"]
        assert (a.drafts[identity(current)] is old) == same
        await assert_primary_works(a, event, current)


@pytest.mark.parametrize("strategy", MODES)
async def test_resumption_cancels_an_unsupported_pending_preview_even_before_any_primary_text(strategy):
    async with call(strategy) as (a, event):
        async with a.llm.lock:
            preview(a, PREVIOUS)
            await drain(a, event)
            assert a.planner.spent == 1 and identity(PREVIOUS) in a.drafts
            primary(a, "TurnResumed")
            await drain(a, event)
        await drain(a, event)
        assert not a.llm.ws.sent and not a.planner.spent
        await assert_primary_works(a, event)


@pytest.mark.parametrize("strategy", MODES)
@pytest.mark.parametrize("stage", ["text", "speech"])
async def test_passing_the_reservation_boundary_prevents_cancellation_and_duplicate_cost(
    strategy, stage
):
    async with call(strategy) as (a, event):
        channel = a.llm if stage == "text" else a.speech.channel
        enter, resume = asyncio.Event(), asyncio.Event()
        original = channel.ws.send_json

        async def pause(message):
            enter.set()
            await resume.wait()
            await original(message)

        channel.ws.send_json = pause
        primary(a, "EagerEndOfTurn", PREVIOUS)
        if stage == "speech":
            await a.llm.ws.sent_count(1)
            await complete_text(a)
        await asyncio.wait_for(enter.wait(), 0.5)
        try:
            expected = ["openai"] if stage == "text" else ["openai", "elevenlabs"]
            assert reservations(a) == expected and not channel.ws.sent
            primary(a, "Update")
            await drain(a, event)
            assert a.planner.spent == 1
            assert a.planner.syntheses == int(stage == "speech")
            primary(a, "Update", PREVIOUS)
            await drain(a, event)
        finally:
            resume.set()
        await channel.ws.sent_count(1 if stage == "text" else 4)
        assert reservations(a) == expected
        assert len(a.llm.ws.sent) == 1 and a.planner.spent == 1
        await assert_primary_works(a, event, PREVIOUS)


@pytest.mark.parametrize(
    ("strategy", "join"), [("assisted", False), ("assisted", True), ("adaptive", False)]
)
async def test_canceling_a_blocked_burst_restores_the_timestamp_of_actual_work(strategy, join):
    async with call(strategy, join=join) as (a, event):
        primary(a, "EagerEndOfTurn", PREVIOUS)
        await a.llm.ws.sent_count(1)
        before = a.planner._last_early
        async with a.llm.lock:
            primary(a, "EagerEndOfTurn", NEW)
            primary(a, "EagerEndOfTurn", "Where is the nearest exit?")
            await drain(a, event)
            assert a.planner.spent == 3 and a.planner._last_early > before
            primary(a, "Update")
            await drain(a, event)
        await drain(a, event)
        assert a.planner.spent == 1 and a.planner._last_early == before
        assert reservations(a) == ["openai"]
        await assert_primary_works(a, event, PREVIOUS)


@pytest.mark.parametrize("join", [False, True])
async def test_withdrawn_burst_does_not_erase_a_prior_split_start(join):
    async with call("assisted", join=join) as (a, event):
        planner = a.planner
        planner.observe(PREVIOUS, "primary", 1.0, eager=True)
        planner.resume(split=True)
        key, _ = planner.observe(NEW, "primary", 1.2, eager=True)
        second, _ = planner.observe("Which entrance is nearer?", "primary", 1.4, eager=True)
        third, _ = planner.observe("Is there a lift?", "primary", 1.5, eager=True)
        planner.withdraw_primary()
        planner.refused(second)
        planner.refused(third)
        assert planner.spent == 2 and planner._last_early == 1.2
        planner.refused(key)
        assert planner.spent == 1 and planner._last_early == 1.0
        assert not planner.observe(PREVIOUS, "local", 1.05)
        assert planner.observe(PREVIOUS, "local", 1.17)
        assert not a.history and not event.done()
