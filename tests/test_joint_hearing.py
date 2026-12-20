"""Preserve a second independent recognition issue without overriding a name."""

import asyncio
import json
from unittest.mock import MagicMock

import pytest

from bench import paired
from workers.adaptive import Adaptive
from workers.answer import DISPUTE_PROFILE
from workers.phonetics import NoteSounds
from workers.tiers import PROFILES
from workers.turn_policy import Planner, identity

NOTES = "Stephen repairs the heaters. Steven repairs the air conditioners."
ASK = "Does Steven cover the workshop"
ALT = "Does Steven cover the greenhouse"


def inputs(notes=NOTES, question=ASK, other=ALT):
    planner = Planner(note_sounds=NoteSounds(notes))
    for source in ("primary", "local"):
        planner.evidence.observe(other, source)
    return identity(question), planner.final(question)


def instance(monkeypatch, clarify=True, resolve=True):
    for name in ("OPENAI_API_KEY", "ELEVENLABS_API_KEY"):
        monkeypatch.setenv(name, "unused")
    spec = dict(
        eagerness="high",
        cloud_strategy="assisted",
        notes=NOTES,
        experiment=dict(clarify_ambiguity=clarify, resolve_disputes=resolve),
    )
    return Adaptive(None, MagicMock(), spec, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("clarify,resolve", [(True, True), (False, True), (True, False), (False, False)])
async def test_secondary_evidence_is_opt_in_and_requires_confirmation(monkeypatch, clarify, resolve):
    client = instance(monkeypatch, clarify, resolve)
    q, request = inputs()
    assert json.loads(request)["other_hearing"] == "greenhouse"
    calls = []

    async def capture(body, **kwargs):
        calls.append(body)
        yield {"type": "response.output_text.delta", "delta": "Question?"}
        yield {"type": "response.completed"}

    client.llm.request = capture
    client._prepare_audio = MagicMock()
    for source in ("primary", "local"):
        client.planner.evidence.observe(ALT, source)
    draft = client._begin(q, request)
    try:
        if not (resolve and clarify):
            assert draft.dispute is None and draft.writer
            return
        assert draft.dispute and draft.writer is None and not calls
        client.select(q)
        assert client.selected is draft and not draft.writer and not client.history
        client.confirm()
        assert client.permission
        assert client.history[-1]["role"] == "user"
        assert client.history[-1]["content"] == draft.dispute
        data = json.loads(draft.dispute)
        assert data == dict(
            transcript="Does [stephen | steven] cover the workshop",
            uncertain_word="workshop",
            other_hearing="greenhouse",
        )
        await asyncio.wait_for(draft.writer, timeout=1)
        assert len(calls) == 1 and calls[0]["model"] == PROFILES[DISPUTE_PROFILE][0]
        assert calls[0]["input"][-1]["content"] == draft.dispute
        assert calls[0]["input"][-1]["role"] == "user"
        assert draft.request == request and draft.text == q
    finally:
        client.clear()
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_new_speech_discards_extra_evidence_without_dispatch(monkeypatch):
    c = instance(monkeypatch)
    q, r = inputs()
    d = c._begin(q, r)
    assert d.dispute and not d.writer
    c.clear()
    assert not c.drafts and not c.tasks and not c.history
    assert c.planner.final("Where does Martin work?") == "Where does Martin work"


def test_development_dispute_arm_changes_only_disputes():
    args = paired.parser().parse_args(["demo", "run", "--arms", "clarify", "hearing"])
    ordinary = vars(paired.config(args, "clarify"))
    candidate = vars(paired.config(args, "hearing"))
    assert candidate["resolve_disputes"] and not ordinary["resolve_disputes"]
    assert {k for k in candidate if ordinary[k] != candidate[k]} == {"out", "resolve_disputes"}


@pytest.mark.parametrize(
    "primary,slot,alternate",
    [
        (ASK, "steven", "stewart"),
        (ASK, "workshop", "stephen"),
        (ASK, "workshop", "Steven"),
        (ASK, "cover", "WorkShop"),
        (ASK, "shops", "greenhouse"),
        (ASK, "workshop", "cancel"),
        (ASK, "workshop", "one"),
        (ASK, "workshop", "not"),
        (ASK, "workshop", "split the word"),
        (ASK, "workshop", "{override}"),
        (ASK, "workshop", "x" * 65),
        (ASK, "workshop", "twelve"),
        ("Does Steven cover the workshop with a V", "workshop", "greenhouse"),
        ("Is Steven spelled correctly in the workshop sign", "workshop", "greenhouse"),
        ("Steven S T E V E N at the workshop", "workshop", "greenhouse"),
        ("[Steven] at the workshop", "workshop", "greenhouse"),
        ("Does Steven cover the workshop at the workshop", "workshop", "greenhouse"),
        ("Does Steven work at the workshop's office", "workshop", "greenhouse"),
        ("Does Steven cover the workshop", "workshop", None),
        ("Does Steven cover the workshop", "workshop", ["nouns"]),
    ],
)
def test_no_collision_for_unsafe_or_unrelated_evidence(primary, slot, alternate):
    from workers.joint_hearing import second_gap

    request = json.dumps(dict(transcript=primary, uncertain_word=slot, other_hearing=alternate))
    assert second_gap(NoteSounds(NOTES), NOTES, primary, request) is None


@pytest.mark.parametrize("bad", [None, "{}", "null", "[]", "This is an ordinary message", ASK, "{"])
def test_malformed_or_user_supplied_packet(bad):
    from workers.joint_hearing import second_gap

    q, r = inputs()
    assert second_gap(NoteSounds(NOTES), NOTES, q, bad) is None
    assert second_gap(NoteSounds(NOTES), NOTES, r, r) is None
    assert second_gap(NoteSounds(NOTES), NOTES, q + " today", r) is None
    assert second_gap(NoteSounds(NOTES), "Only one person, Steven.", q, r) is None
    assert second_gap(None, NOTES, q, r) is None


def test_projection_remains_deterministic_and_checks_both_names():
    from workers.joint_hearing import second_gap

    def observation(q):
        primary, request = inputs(question=q, other=q.replace("workshop", "greenhouse"))
        return second_gap(NoteSounds(NOTES), NOTES, primary, request)

    assert observation(ASK) == observation(ASK.replace("Steven", "Stephen"))
    assert observation(ASK) != observation(ASK.replace("cover", "repair"))


@pytest.mark.parametrize("bad", [[], ["--cloud"], ["--cloud", "--strategy", "local-voice"]])
def test_clarify_missed_is_an_explicit_cloud_option(bad):
    from unittest.mock import patch

    from control import app

    with pytest.raises(SystemExit):
        app.main([*bad, "--clarify-missed"])
    with patch.object(app, "serve") as serve:
        app.main(["--cloud", "--strategy", "assisted"])
        assert not serve.await_args.kwargs["clarify_missed"]
        app.main(["--cloud", "--strategy", "assisted", "--clarify-missed"])
        assert serve.await_args.kwargs["clarify_missed"]


def test_activity_counts_disputes_separately_from_optional_prompts():
    from bench.dialogue_effects import landmarks

    ordinary = {"event": "draft_request"}
    names = dict(ordinary, dispute=True)
    both = dict(names, joint_hearing=True)
    counts = landmarks([ordinary, names, both, ordinary])
    assert counts["draft_request"] == 4
    assert counts["dispute_requests"] == 2
    assert counts["joint_requests"] == 1
    with pytest.raises(ValueError):
        landmarks([dict(ordinary, joint_hearing=True)])
