"""Do not invent a name when the current notes provide no ambiguity."""

import asyncio
import json
from unittest.mock import MagicMock

import pytest

from control.budget import CloudMeter
from scripts.soundalikes import homophones
from workers.adaptive import Adaptive
from workers.answer import disputed_word
from workers.phonetics import NoteSounds
from workers.tiers import PROFILES
from workers.turn_policy import Planner, identity


def test_index_uses_phonemes_and_stress_not_test_words():
    pairs = homophones(
        [
            "fictional F IH1 K",
            "fictional(2) F IY0 K",
            "version V EH0 R",
            "version(2) F IY0 K # variant",
            "short F IY1 K",
            "a F IY0 K",
        ]
    )
    assert list(pairs) == ["F IY0 K\tfictional version\n"]


NAMES = "Stephen checks passes downstairs. Steven works upstairs."


@pytest.mark.parametrize("word", ["Stephen", "Steven", "steven"])
def test_exact_spoken_contrast_with_identical_recognizers(word):
    p = Planner(note_sounds=NoteSounds(NAMES))
    q = f"Where can I find {word} today?"
    p.evidence.observe(q, "local")
    p.evidence.observe(q, "primary")
    req = p.final(q, [1.0] * len(q.split()))
    assert json.loads(req)["transcript"] == identity(q)
    assert disputed_word(NAMES, identity(q), req) == "Where can I find [stephen | steven] today"
    assert Planner().final(q) == identity(q)


@pytest.mark.parametrize(
    ("notes", "q"),
    [
        ("Only Steven works here.", "When can I see Steven again?"),
        ("One forest and one forrest.", "How much for the forest tour?"),
        ("Right stays, Write leaves.", "When will Right be here?"),
        ("Kathy, Cathy or Kathie.", "Will Kathy be around?"),
        (NAMES, "Where are Steven and Stephen today?"),
        (NAMES, "Can Steven see Steven?"),
        (NAMES, "When is Steven's appointment?"),
        (NAMES, "When does Steven-James arrive?"),
        (NAMES, "Did Steven with a V arrive?"),
        (NAMES, "I mean Steven, S T E V E N."),
        (NAMES, "Who is [Steven] today?"),
        (NAMES, "Is it spelled Steven?"),
        (NAMES, "Steven?"),
    ],
)
def test_conservative_bounds(notes, q):
    assert NoteSounds(notes).request(q) == q


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled,confirmed", [(True, True), (True, False), (False, True)])
async def test_only_confirmed_opt_in_makes_a_stronger_request(enabled, confirmed, tmp_path, monkeypatch):
    for k in ["OPENAI_API_KEY", "ELEVENLABS_API_KEY"]:
        monkeypatch.setenv(k, "test")
    meter = CloudMeter(tmp_path / "budget.sqlite")
    c = Adaptive(
        None,
        MagicMock(),
        dict(
            notes=NAMES,
            eagerness="high",
            cloud_strategy="assisted",
            experiment=dict(resolve_disputes=enabled),
        ),
        meter,
    )
    submitted = []

    async def request(body, *, before_send):
        if body["max_output_tokens"] != 16:
            submitted.append(body)
        yield dict(type="response.output_text.delta", delta="Reply.")
        yield dict(type="response.completed")

    async def chunks(text, *, live=None):
        yield bytes([10, 70]) * 120

    c.llm.request = request
    c.speech.chunks = chunks
    q = "Where can I find Steven today?"
    try:
        c.propose(q, "primary", eager=True)
        c.select(q)
        await asyncio.sleep(0)
        if enabled:
            assert not submitted
        if confirmed:
            c.confirm()
        else:
            c.clear()
        while c.tasks:
            await asyncio.gather(*tuple(c.tasks), return_exceptions=True)
            await asyncio.sleep(0)
        assert len(submitted) == int(confirmed)
        if confirmed:
            request_body = submitted[0]
            assert request_body["model"] == PROFILES["sol-fast" if enabled else c.profile][0]
            if enabled:
                assert "[stephen | steven]" in request_body["input"][-1]["content"]
                assert json.loads(c.history[-1]["content"])["transcript"] == identity(q)
            assert c.final.text == q
    finally:
        c.clear()
        meter.close()
