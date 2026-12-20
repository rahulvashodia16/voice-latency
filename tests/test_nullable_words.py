"""Synthetic nullable primary updates must not terminate recognition."""

import pytest

from tests.test_preview_revision import (
    MODES,
    PREVIOUS,
    assert_primary_works,
    call,
    drain,
    primary,
)

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("strategy", MODES)
@pytest.mark.parametrize("text", [None, ""])
async def test_empty_primary_update_with_null_words_is_a_withdrawal(monkeypatch, strategy, text):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test")
    async with call(strategy) as (a, event):
        primary(a, "EagerEndOfTurn", PREVIOUS)
        await a.llm.ws.sent_count(1)
        update = dict(event="Update", turn_index=1, transcript=text, words=None)
        assert a.input.empty_update(update)
        a.input.emit(update)
        await drain(a, event)
        assert not a.current_text and not a.current_scores and not a.current_confidence
        assert not a.input.failed
        await assert_primary_works(a, event)

