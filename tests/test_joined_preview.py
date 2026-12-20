"""Study private evidence, selection and supersession with no provider contact."""

import asyncio
from unittest.mock import MagicMock

import pytest

from bench import paired
from workers.adaptive import Adaptive
from workers.join_previews import JoinedPlanner, extension


def test_extension_is_optional_and_logged_in_the_plan():
    args = paired.parser().parse_args(["a", "b", "--arms", "joined", "combined"])
    assert paired.config(args, "joined").join_previews
    assert not paired.config(args, "combined").join_previews


def test_short_correction_cannot_reuse_old_hypothesis():
    assert not extension("Do I go east", "Do I go west instead?")
    planner = JoinedPlanner(coordinate=True)
    planner.observe("When does the train", "primary", 0.0)
    key, _ = planner.observe("What does the train cost?", "local", 0.2)
    assert key == "When does the train cost"
    planner.resume(split=True)
    assert not planner.started
    planner.observe("What does the train cost?", "local", 0.24)
    assert key not in planner.started


@pytest.mark.parametrize("backend", ["overlap", "adaptive", "hybrid", "openai"])
def test_requires_primary_and_local(backend):
    with pytest.raises(ValueError, match="Joining previews"):
        Adaptive(
            None,
            MagicMock(),
            {"eagerness": "high", "cloud_strategy": backend, "experiment": {"join_previews": True}},
            None,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", [False, True])
async def test_shared_words_do_not_grant_authority(changed, monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "unused")
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    trace = MagicMock()
    c = Adaptive(
        None,
        trace,
        {"eagerness": "high", "cloud_strategy": "assisted", "experiment": {"join_previews": True}},
        None,
    )
    submitted = []
    spoken = []

    async def write(history, request, **kwargs):
        submitted.append(request)
        yield "The train goes north." if request.endswith("depart") else "The platform is covered."

    async def voice(text, *, live=None):
        spoken.append(text)
        yield b"\x01\x04" * 2400

    c.tokens = write
    c.speech.spare = lambda: True
    c.speech.chunks = voice
    prompt = "Where does the train depart"
    try:
        c.propose("Where does the train", "primary")
        c.propose("When does the train depart?", "local")
        await c.drafts[prompt].writer
        assert submitted == [prompt] and c.drafts[prompt].joined
        assert not spoken and not c.history and not c.final and not c.permission
        assert prompt not in c.planner.latest.values()
        assert not [x async for x in c.speak("The train goes north.")]
        text = "Where does the train wait?" if changed else prompt + "?"
        c.select(text)
        c.confirm()
        async with asyncio.timeout(2):
            (answer,) = [token async for token in c.reply(text)]
            frames = [frame async for frame in c.speak(answer)]
        assert frames == [b"\x01\x04" * 2400]
        assert not [frame async for frame in c.speak(answer)]
        assert c.history == [dict(role="user", content=text)]
        assert c.final.request == text.rstrip("?")
        assert spoken == ["The platform is covered." if changed else "The train goes north."]
        assert len(submitted) == (2 if changed else 1)
    finally:
        c.clear()
        await asyncio.gather(*tuple(c.tasks), return_exceptions=True)
