"""The prompt choice changes no other generation or release settings."""

from unittest.mock import MagicMock, patch

import pytest

from bench import paired
from bench.hearing_policy import DECISION
from control import app
from workers.adaptive import Adaptive
from workers.answer import DISPUTE_RULE, INTENT, instructions
from workers.clarification import response_instructions


@pytest.mark.parametrize("notes", ["", "The report is complete.\nSecond line."])
@pytest.mark.parametrize("disputed", [False, True])
def test_matches_both_tested_prompts(notes, disputed):
    baseline = response_instructions(notes, clarify=False, disputed=disputed)
    assert baseline == instructions(notes, disputed=disputed)
    candidate = response_instructions(notes, clarify=True, disputed=disputed)
    assert candidate == (
        DECISION + (DISPUTE_RULE if disputed else "") + (f"\nCall notes:\n{notes}" if notes else "")
    )


def test_explicit_development_arm():
    args = paired.parser().parse_args(["demo", "run", "--arms", "clarify", "combined"])
    primary = vars(paired.config(args, "combined"))
    variant = vars(paired.config(args, "clarify"))
    assert not primary["clarify_ambiguity"] and variant["clarify_ambiguity"]
    assert {key for key in variant if primary[key] != variant[key]} == {"out", "clarify_ambiguity"}


def test_server_requires_compatible_mode():
    with pytest.raises(SystemExit):
        app.main(["--cloud", "--clarify-ambiguity"])
    with patch.object(app, "serve") as serve:
        app.main(["--cloud", "--strategy", "assisted", "--clarify-ambiguity"])
        assert serve.await_args.kwargs["clarify_ambiguity"] is True


@pytest.mark.asyncio
async def test_prompt_never_grants_release_or_changes_intent(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "unused")
    spec = {"eagerness": "high", "cloud_strategy": "assisted", "notes": "One note."}
    ordinary = Adaptive(None, MagicMock(), spec, None)
    spec["experiment"] = {"clarify_ambiguity": True}
    aware = Adaptive(None, MagicMock(), spec, None)
    assert ordinary.prompt == instructions(spec["notes"])
    assert aware.prompt.startswith(DECISION) and aware.prompt.endswith(spec["notes"])
    assert ordinary.profile == aware.profile
    assert not aware.history and not aware.selected and not aware.permission
    bodies = []

    async def capture(body, **kwargs):
        bodies.append(body)
        yield {"type": "response.output_text.delta", "delta": "one"}
        yield {"type": "response.completed"}

    for worker in (ordinary, aware):
        worker.llm.request = capture
        for intent in (True, False):
            assert [x async for x in worker.tokens([], "Request", intent=intent)] == ["one"]
        assert not worker.final and not worker.permission and not worker.history
        worker.clear()
    assert bodies[0] == bodies[2]
    assert bodies[0]["input"][0]["content"] == INTENT
    assert bodies[3]["input"][0]["content"] == aware.prompt
    assert bodies[3]["input"][1:] == bodies[1]["input"][1:]
    assert {k for k in bodies[3] if bodies[1][k] != bodies[3][k]} == {"input"}


def test_malformed_switch_is_rejected():
    with pytest.raises(ValueError, match="ambiguity"):
        Adaptive(
            None,
            MagicMock(),
            {
                "eagerness": "high",
                "cloud_strategy": "assisted",
                "experiment": {"clarify_ambiguity": "false"},
            },
            None,
        )
