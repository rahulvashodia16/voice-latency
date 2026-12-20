"""Ordering of optional hints relative to a primary resumption."""

import pytest

from tests.test_preview_revision import (
    MODES,
    PREVIOUS,
    assert_primary_works,
    call,
    drain,
    preview,
    primary,
    reservations,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def no_credentials(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test")


@pytest.mark.parametrize("strategy", MODES)
async def test_queued_preview_cannot_appear_new_after_a_resumption(strategy):
    async with call(strategy) as (a, event):
        preview(a, PREVIOUS)
        primary(a, "TurnResumed")
        await drain(a, event)
        assert not a.drafts and not a.planner.spent and not reservations(a)
        assert not a.llm.ws.sent
        await assert_primary_works(a, event)


@pytest.mark.parametrize("strategy", MODES)
async def test_preview_received_after_resumption_remains_eligible(strategy):
    async with call(strategy) as (a, event):
        primary(a, "TurnResumed")
        preview(a, PREVIOUS)
        await drain(a, event)
        await a.llm.ws.sent_count(1)
        assert a.planner.spent == 1 and reservations(a) == ["openai"]
        await assert_primary_works(a, event, PREVIOUS)

