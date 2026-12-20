"""Interactive sessions must not inherit benchmark answers, timeouts or dollars."""

import asyncio
import json
import subprocess
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import aiohttp
import pytest

from control import rooms
from control.app import configure, visible
from control.budget import LIMITS, check_voice_credit
from control.site import Site
from workers import common


@pytest.mark.parametrize("worker", ["livekit", "pipecat"])
def test_sentence_stream_does_not_wait_for_close_or_replay_old_audio(worker):
    python = rooms.ROOT / "workers" / worker / ".venv/bin/python"
    if not python.exists():
        pytest.skip("Full worker environment required")
    subprocess.run(
        [str(python), "-m", "tests.stream_probe", worker],
        cwd=rooms.ROOT,
        env=rooms.child_env(),
        check=True,
        timeout=30,
    )


def test_live_prompt_and_guards_are_separate_from_the_benchmark(monkeypatch):
    monkeypatch.setattr(common, "send", lambda *a, **k: None)
    live = common.Trace(live=True)
    for _ in range(12):
        live.request()
        live.text("A full sentence with some helpful detail. " * 5)
        live.sent(1280)
    assert live.attempt == 12 and live.chars > 240
    assert not getattr(live, "sent_at", None)
    prompt = common.instructions("live", "Bike shop. Closes at six.")
    assert "Bike shop" in prompt
    assert "Thursday" not in prompt and "five PM" not in prompt and "words or" not in prompt
    assert common.instructions("H") == common.DRAFT_PROMPTS["H"]
    assert common.instructions("A") == common.PROMPT
    assert common.SETTINGS["live"] == (0.75, 0.40)
    short = common.Trace()
    for _ in range(5):
        short.request()
    with pytest.raises(RuntimeError, match="request cap"):
        short.request()
    with pytest.raises(RuntimeError, match="character cap"):
        short.text("x" * 241)


@pytest.mark.asyncio
async def test_mic_mode_is_server_controlled():
    site = Site()
    calls = []

    async def start(**params):
        calls.append(params)
        return {"room": "room"}

    configure(site, SimpleNamespace(paid=True, start=start, active=None))
    async with site, aiohttp.ClientSession(headers={"Origin": site.url}) as http:
        url = site.url + "/api/start"
        args = dict(worker="pipecat", condition="live", eagerness="medium", clip="mic", notes="Studio")
        for change in [
            {"condition": "G"},
            {"clip": "dev-short-01"},
            {"live": True},
            {"notes": "x" * 601},
            {"notes": 3},
            {"notes": "bad\x00input"},
            {"notes": "\ud800"},
        ]:
            assert (await http.post(url, json={**args, **change})).status == 400
        assert not calls
        assert (await http.post(url, json=args)).status == 200
        assert calls[0]["history"] == "" and calls[0]["notes"] == "Studio"


@pytest.mark.asyncio
async def test_local_call_has_no_access_to_cloud_benchmark_inputs(monkeypatch, tmp_path):
    from control import app

    monkeypatch.setattr(app, "FIXTURES", tmp_path / "missing")
    site = Site()
    calls = []

    async def start(**params):
        calls.append(params)
        return {"room": "fresh"}

    configure(site, SimpleNamespace(paid=False, local=True, start=start, active=None))
    async with site, aiohttp.ClientSession(headers={"Origin": site.url}) as http:
        data = await (await http.get(site.url + "/api/status")).json()
        assert data["local"] and not data["paid"] and not data["clips"]
        assert (await http.get(site.url + "/fixtures/index.json")).status == 404
        url = site.url + "/api/start"
        params = dict(worker="livekit", condition="live", clip="mic", eagerness="balanced")
        for change in ({"worker": "livekit_realtime"}, {"condition": "G"}, {"clip": "dev-short-01"},
                       {"training":"conversation"},{"training":"arbitrary-file.gguf"}):
            assert (await http.post(url, json={**params, **change})).status == 400
        assert not calls
        assert (await http.post(url, json=params)).status == 200
        assert not calls[0]["history"] and not calls[0]["notes"]


@pytest.fixture
def interactive(tmp_path, monkeypatch):
    monkeypatch.setattr(rooms, "LOCAL", tmp_path)
    for key in rooms.KEYS:
        monkeypatch.setenv(key, "unused")
    lab = rooms.Lab(paid=True, interactive=True)
    lab.url = "ws://127.0.0.1:1"
    lab.budget.reserve("archived", "pipecat")
    monkeypatch.setitem(LIMITS, "elevenlabs", 5)
    worker = lab.workers["pipecat"]
    specs = []

    async def ready():
        return ""

    async def start(spec):
        worker.events = []
        specs.append(spec)

    monkeypatch.setattr(rooms, "check_voice_credit", ready)
    monkeypatch.setattr(worker, "boot", ready)
    monkeypatch.setattr(worker, "start", start)
    yield lab, worker, specs
    lab.budget.close()


@pytest.mark.asyncio
async def test_live_has_no_fixed_deadline_and_fault_is_reported(interactive, tmp_path):
    lab, worker, specs = interactive
    baseline = lab.budget.total()
    info = await lab.start("pipecat", "live", notes="Office")
    try:
        assert info["seconds"] is None and specs[0]["notes"] == "Office"
        assert not specs[0]["meter_speech"]
        worker.events.extend([{"event": "final", "text": "private"}, {"event": "llm_request"}])
        worker.events.append({"event": "failure", "kind": "quota"})
        await asyncio.wait_for(lab.watchdog, 3)
        assert lab.active is None
        assert "credit" in lab.active_info["reason"].lower()
        assert lab.budget.total() == baseline
        entry = (tmp_path / "interactive.jsonl").read_text()
        assert "private" not in entry and json.loads(entry)["requests"] == 1
    finally:
        await lab.stop()


@pytest.mark.asyncio
async def test_no_credit_preflight_refuses_before_start(interactive, monkeypatch):
    lab, _, specs = interactive

    async def denied():
        raise RuntimeError("No speech credits remaining")

    monkeypatch.setattr(rooms, "check_voice_credit", denied)
    with pytest.raises(RuntimeError, match="credits"):
        await lab.start("pipecat", "live")
    assert not specs and not lab.active


@pytest.mark.asyncio
async def test_abandoned_session_cleans_up(interactive):
    lab, _, _ = interactive
    try:
        await lab.start("pipecat", "live")
        lab.active_info["heartbeat"] -= 35
        await asyncio.wait_for(lab.watchdog, 3)
        assert not lab.active and "browser" in lab.active_info["reason"].lower()
    finally:
        await lab.stop()


def test_no_private_error_details_or_unspoken_words(monkeypatch):
    seen = []
    monkeypatch.setattr(common, "send", lambda event, **data: seen.append((event, data["kind"])))
    trace = common.Trace(live=True, interactive=True)
    trace.failure("retryable connection", recoverable=True)
    trace.failure("429 insufficient_quota api-key=sensitive", recoverable=True)
    trace.failure("rate_limit")
    trace.failure("401")
    trace.failure("elevenlabs spending limit")
    assert seen == [("failure", "quota"), ("failure", "rate"), ("failure", "auth"), ("failure", "budget")]
    events = [dict(event="answer", interrupted=True, text="Never spoken")]
    assert visible(events) == [dict(event="answer", text="Interrupted by caller")]


@pytest.mark.asyncio
async def test_credit_preflight_handles_restricted_key_and_overage(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test")
    session = MagicMock()
    monkeypatch.setattr(aiohttp, "ClientSession", session)
    request = MagicMock()
    session.return_value.__aenter__.return_value.get = request
    response = request.return_value.__aenter__.return_value
    response.status = 403
    assert "verified" in await check_voice_credit()
    assert request.call_args.kwargs["allow_redirects"] is False
    response.status = 200
    data = dict(character_limit=100, character_count=100, can_extend_character_limit=False)
    response.json.return_value = data
    with pytest.raises(RuntimeError, match="No ElevenLabs"):
        await check_voice_credit()
    data["can_extend_character_limit"] = True
    assert "low" in await check_voice_credit()
    data["character_limit"] += 5000
    assert await check_voice_credit() == ""


@pytest.mark.asyncio
async def test_live_poll_explains_silence_and_expiry(interactive):
    lab, worker, _ = interactive
    site = Site()
    configure(site, lab)
    async with site, aiohttp.ClientSession(headers={"Origin": site.url}) as http:
        info = await lab.start("pipecat", "live")
        lab.active_info.update(clip="mic", waiting=time.monotonic() - 15)
        poll = dict(room=info["room"], action="poll")
        url = site.url + "/api/session"
        worker.events.append(dict(event="generated", text="private"))
        events = await (await http.post(url, json=poll)).json()
        assert events[-1]["event"] == "slow" and "private" not in str(events)
        lab.active_info.update(activity=time.monotonic() - 110)
        events = await (await http.post(url, json=poll)).json()
        assert events[-1]["event"] == "idle"
        lab.active_info.update(activity=time.monotonic() - 121)
        await asyncio.wait_for(lab.watchdog, 2)
        response = await http.post(url, json=poll)
        assert response.status == 410 and "two minutes" in await response.text()
