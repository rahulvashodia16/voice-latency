"""Exercise cancellation-resistant providers without sockets or model loading."""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from workers.adaptive import Adaptive, Audio
from workers.common import ADAPTIVE_STRATEGIES
from workers.voice_streams import ProviderFault

pytestmark = pytest.mark.asyncio
QUESTION = "Which gate is open?"
WORDS = "The east gate."
PCM = b"\x10\x05" * 240


@pytest.fixture(params=ADAPTIVE_STRATEGIES)
def agent(request, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "unused")
    a = Adaptive(None, MagicMock(), {"eagerness": "high", "cloud_strategy": request.param}, None)
    if hasattr(a.speech, "thread"):
        a.speech.thread.shutdown(wait=False)
    a.speech = SimpleNamespace(spare=lambda: True)
    yield a
    a.clear()


async def retire(entered, resume):
    entered.set()
    try:
        await resume.wait()
    except asyncio.CancelledError:
        await resume.wait()


@pytest.mark.parametrize("change", ["epoch", "buffer", "live_shared_opening"])
async def test_late_voice_failure_requires_the_same_epoch_and_buffer(agent, change):
    a = agent
    entered, resume = asyncio.Event(), asyncio.Event()
    calls = []

    async def voice(text):
        calls.append(text)
        if len(calls) == 1:
            await retire(entered, resume)
            raise ProviderFault("temporary", retryable=True)
        yield PCM

    a.confirmed_only = True
    a.speech.chunks = voice
    owner = a._begin(QUESTION, QUESTION)
    owner.opening = WORDS
    old = a.render(WORDS, owner)
    await asyncio.wait_for(entered.wait(), .2)
    if change == "epoch":
        a.clear()
    elif change == "buffer":
        a.audio[WORDS] = Audio()
    a.select("Which gate is open today?")
    a.selected.opening = WORDS
    resume.set()
    await asyncio.wait_for(old.writer, .3)
    if change == "live_shared_opening":
        # Exact same opening, live private lane, selected after it started.
        assert old.ready and a.recovered and calls == [WORDS, WORDS]
    else:
        assert not old.ready and not a.recovered and calls == [WORDS]
        assert not [c for c in a.trace.log.call_args_list if c.args[0] == "speech_retry"]


async def test_retired_text_cannot_schedule_audio_for_new_identical_request(agent):
    a = agent
    entered, resume = asyncio.Event(), asyncio.Event()
    spoken = []

    async def model(body, **kwargs):
        await retire(entered, resume)
        yield {"type": "response.output_text.delta", "delta": WORDS}
        yield {"type": "response.completed", "response": {}}

    async def voice(text):
        spoken.append(text)
        yield PCM

    a.speech.chunks = voice
    a.llm.request = model
    old = a._begin(QUESTION, QUESTION)
    await asyncio.wait_for(entered.wait(), .2)
    a.clear()
    a.confirmed_only = True
    new = a._begin(QUESTION, QUESTION)
    a.planner.audible_candidate = MagicMock(return_value=True)
    resume.set()
    await asyncio.wait_for(old.writer, .2)
    await asyncio.gather(*tuple(a.tasks), return_exceptions=True)
    assert new is not old and not new.opening
    assert not a.audio and not spoken
