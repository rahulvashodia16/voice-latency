"""Private spelling never changes endpoint, request identity, or speech authority."""

import asyncio
from unittest.mock import MagicMock

import pytest

from bench import paired
from workers.adaptive import Adaptive


def agent(monkeypatch, strategy="assisted", **options):
    for p in ["ELEVENLABS_API_KEY", "OPENAI_API_KEY"]:
        monkeypatch.setenv(p, "test")
    return Adaptive(
        None, MagicMock(),
        dict(eagerness="high", cloud_strategy=strategy, experiment=options), None,
    )


def test_experiment_off_by_default(monkeypatch):
    args = paired.parser().parse_args(["a", "b", "--arms", "worded", "combined"])
    assert paired.config(args, "worded").worded
    assert not paired.config(args, "combined").worded
    assert not agent(monkeypatch).worded


@pytest.mark.parametrize(("strategy", "options"), [
    ("assisted", {"worded": 1}),
    ("assisted", {"worded": True, "join_previews": True}),
    ("assisted", {"worded": True, "resolve_disputes": True}),
    ("openai", {"worded": True}),
    ("hybrid-v2", {"worded": True}),
    ("adaptive", {"worded": True}),
    ("local-voice", {"worded": True}),
])
def test_only_controlled_assisted_option_supported(monkeypatch, strategy, options):
    with pytest.raises(ValueError, match="Private spelling"):
        agent(monkeypatch, strategy, **options)


@pytest.mark.asyncio
@pytest.mark.parametrize("branch", ["matching", "changed", "original", "same-prefix", "negative", "resume", "hint"])
async def test_exact_primary_after_private_spelling(monkeypatch, branch):
    c = agent(monkeypatch, worded=True)
    drafts, spoken = [], []
    heard = "How much does a set of 26 cost?"
    anticipated = "How much does a set of twenty six cost"
    old, new = "First proposed answer.", "Different answer."

    async def write(history, request, **kwargs):
        drafts.append(request)
        yield old if request == anticipated else new

    async def voice(text, *, live=None):
        spoken.append(text)
        yield b"\x01\x04" * 2400

    c.tokens = write
    c.speech.spare = lambda: True
    c.speech.chunks = voice
    try:
        c._start(1)
        c.propose(heard, "local")
        draft = c.drafts[anticipated]
        await draft.writer
        assert drafts == [anticipated] and draft.worded
        assert c.planner.latest == {"local": heard[:-1]}
        assert not c.planner.voicing and not c.planner.syntheses
        assert not c.permission and not c.final and not c.history and not spoken
        assert not [frame async for frame in c.speak(old)]
        if branch == "resume":
            c.planner.resume()
            c._retire_waiting()
            assert not c.history and not c.permission
        final = {
            "original": heard,
            "changed": "How much does a set of sixty two cost?",
            "same-prefix": anticipated + " with tax?",
            "negative": "How much does a set of minus twenty six cost?",
            "resume": "How much does a set of seven cost?",
        }.get(branch, anticipated + "?")
        if branch == "hint":
            # A late alternative hearing cannot be dropped to reuse a writer.
            monkeypatch.setattr(c.planner, "final", lambda *args: '{"transcript":"ambiguous"}')
        c.select(final)
        assert (c.selected is draft) == (branch == "matching")
        assert c.confirm() == ("end", final)
        async with asyncio.timeout(2):
            answer, = [value async for value in c.reply(final)]
            assert [f async for f in c.speak(answer)] == [b"\x01\x04" * 2400]
        assert spoken == [old if branch == "matching" else new]
        assert len(drafts) == (1 if branch == "matching" else 2)
        assert c.history == [dict(role="user", content=c.final.request if branch == "hint" else final)]
    finally:
        c.clear()
        await asyncio.gather(*tuple(c.tasks), return_exceptions=True)

