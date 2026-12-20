"""Inspect the real controller-to-worker boundary without a provider request."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import web

from control import app, rooms
from workers import answer, cloud, common
from workers.adaptive import Adaptive
from workers.tiers import request_body


@pytest.mark.parametrize("worker", ["livekit", "pipecat"])
@pytest.mark.parametrize("strategy", common.LIVE_STRATEGIES)
@pytest.mark.asyncio
async def test_live_cloud_worker_never_gets_demonstration_or_evaluation_fields(
    monkeypatch, worker, strategy
):
    for key in rooms.KEYS:
        monkeypatch.setenv(key, "dummy")
    monkeypatch.setattr(rooms, "check_voice_credit", AsyncMock(return_value=""))
    monkeypatch.setattr(rooms, "Budget", MagicMock())
    lab = rooms.Lab(paid=True, interactive=True, cloud=True, pcm=True, cloud_strategy=strategy)
    if strategy in {"hybrid", "hybrid-v2"}:
        assert lab.provider_keys == ("OPENAI_API_KEY",)
    lab.url = "ws://unused.invalid"
    lab.token = MagicMock(return_value="unused")
    target = lab.workers[worker]
    target.boot = AsyncMock()
    target.start = AsyncMock()
    lab._watch = AsyncMock()

    for mode in set(common.SETTINGS) - {"live"}:
        with pytest.raises(ValueError):
            await lab.start(worker, mode)
    with pytest.raises(ValueError, match="without preset history"):
        await lab.start(worker, "live", history="Example answer")
    target.boot.assert_not_called()

    notes = "The workshop closes at noon."
    site = SimpleNamespace(app=web.Application())
    app.configure(site, lab)
    assert not site.serve_fixtures
    routes = {route.resource.canonical: route.handler for route in site.app.router.routes()}
    assert not json.loads((await routes["/api/report"](None)).text)
    status = json.loads((await routes["/api/status"](None)).text)
    assert not status["rehearsals"] and not status["clips"]
    call = dict(condition="live", eagerness="high", notes=notes, worker=worker, clip="mic")

    async def submit(**extra):
        body = call | extra
        return await routes["/api/start"](
            SimpleNamespace(
                headers={}, content_type="application/json", content_length=len(json.dumps(body)),
                json=AsyncMock(return_value=body),
            )
        )

    for field in (
        "training", "history", "question", "answer", "answer_key", "reference",
        "end", "prompt", "experiment", "target", "transcript", "session_id",
    ):
        with pytest.raises(web.HTTPBadRequest):
            await submit(**{field: "private evaluation marker"})
    with pytest.raises(web.HTTPBadRequest):
        await submit(condition="live", clip="interrupt")
    target.boot.assert_not_called()
    await submit()
    await asyncio.wait_for(lab.watchdog, 1)
    target.start.assert_awaited_once()
    (spec,) = target.start.await_args.args
    assert set(spec) == {
        "action",
        "worker",
        "url",
        "condition",
        "room",
        "token",
        "caller_identity",
        "history",
        "eagerness",
        "meter_speech",
        "interactive",
        "cloud",
        "answer_profile",
        "pcm",
        "isolated_input",
        "preview_asr",
        "cloud_strategy",
        "experiment",
        "notes",
    }
    assert spec["condition"] == "live" and spec["cloud_strategy"] == strategy
    assert spec["history"] == "" and spec["experiment"] == {}
    assert spec["notes"] == notes
    for prompt in (answer.instructions(notes), common.instructions("live", notes)):
        assert notes in prompt
        assert "Thursday" not in prompt and "appointment desk" not in prompt

    payload = json.loads(json.dumps(spec))
    legacy = strategy == "overlap"
    factory = cloud.Cloud if legacy else Adaptive
    agent = factory(None, MagicMock(), payload, MagicMock())
    outgoing = []

    async def intercept(body, **kwargs):
        outgoing.append(body)
        yield {"type": "response.output_text.delta", "delta": "example"}
        yield {"type": "response.completed"}

    agent.llm.request = intercept
    heard = "Is the workshop open?"
    assert not agent.history
    if legacy:
        stream = agent.tokens([], heard, agent.llm)
        policy = cloud.POLICY + "\nBackground for related questions only: " + notes
    else:
        stream = agent.tokens([], heard)
        policy = answer.instructions(notes)
    assert [p async for p in stream] == ["example"]
    assert outgoing == [request_body(agent.profile, [
        {"role": "system", "content": policy},
        {"role": "user", "content": heard},
    ])]
    assert "private evaluation marker" not in json.dumps(outgoing)
    assert not agent.history and agent.final is None
    if not legacy:
        assert not agent.permission
    agent.clear()

