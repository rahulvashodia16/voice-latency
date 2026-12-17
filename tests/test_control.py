import aiohttp
import pytest

from control.app import configure, visible
from control.rooms import Lab
from control.site import Site


@pytest.mark.asyncio
async def test_replay_only_and_local_origin():
    server = Site()
    configure(server)
    async with server, aiohttp.ClientSession() as client:
        url = server.url
        info = await client.get(url + "/api/status")
        data = await info.json()
        assert not data["paid"] and len(data["clips"]) >= 36
        assert "token" not in str(data)
        bad = await client.get(url + "/api/report", headers={"Host": "elsewhere.test"})
        assert bad.status == 403
        for origin in ("https://example.org", url):
            r = await client.post(url + "/api/start", json={}, headers={"Origin": origin})
            assert r.status == 403
        assert (await client.get(url + "/.env")).status == 404


@pytest.mark.asyncio
async def test_budget_cannot_be_reached_by_malformed_start():
    server = Site()
    lab = Lab(paid=True)
    try:
        configure(server, lab)
        async with server, aiohttp.ClientSession(headers={"Origin": server.url}) as http:
            url = server.url + "/api/start"
            params = dict(worker="pipecat", condition="A", clip="dev-short-01", eagerness="high")
            for invalid in (
                {"condition": "D"},
                {"clip": "../.env"},
                {"worker": "root"},
                {"history": "override"},
                {"eagerness": []},
                {"clip": "interrupt"},
            ):
                assert (await http.post(url, json={**params, **invalid})).status == 400
            assert lab.active is None
    finally:
        lab.budget.close()


def test_session_view_cannot_leak_config():
    events = [dict(event="config", token="secret"), dict(event="final", text="Question", token="secret")]
    assert visible(events) == [{"event": "final", "text": "Question"}]
    events.insert(1, dict(event="raw_final", text="Actual caller question"))
    assert visible(events) == [dict(event="final", text="Actual caller question")]


@pytest.mark.asyncio
async def test_controller_clears_failed_start_and_ignores_stale_stop(tmp_path, monkeypatch):
    from control import rooms

    monkeypatch.setattr(rooms, "LOCAL", tmp_path)
    for k in rooms.KEYS:
        monkeypatch.setenv(k, "test")
    lab = Lab(paid=True)
    lab.url = "ws://127.0.0.1:1"
    worker = lab.workers["livekit"]
    first = True

    async def boot():
        pass

    async def start(spec):
        nonlocal first
        if first:
            first = False
            raise RuntimeError("handshake failed")

    monkeypatch.setattr(worker, "boot", boot)
    monkeypatch.setattr(worker, "start", start)
    try:
        with pytest.raises(RuntimeError, match="handshake failed"):
            await lab.start("livekit")
        assert lab.active is None
        previous = lab.active_info["session_id"]
        new = await lab.start("livekit")
        with pytest.raises(RuntimeError, match="Another session"):
            await lab.start("pipecat")
        await lab.stop(previous)
        assert lab.active is worker and lab.active_info["session_id"] == new["room"]
        await lab.stop(new["room"])
        assert lab.active is None and lab.watchdog is None
    finally:
        await lab.stop()
        lab.budget.close()


@pytest.mark.asyncio
async def test_agent_onset_uses_active_recorded_session_only():
    from types import SimpleNamespace

    import numpy as np

    info = dict(session_id="example", clip="dev-short-01")
    server = Site()
    configure(server, SimpleNamespace(paid=True, active=True, active_info=info))
    headers = {"Origin": server.url, "X-Session-Id": "example"}
    async with server, aiohttp.ClientSession(headers=headers) as http:
        url = server.url + "/api/onset"
        track = np.zeros(9600, dtype="<i2")
        assert await (await http.post(url, data=track.tobytes())).json() is None
        track[4800:] = 3000
        assert await (await http.post(url, data=track.tobytes())).json() == 4800
        assert (await http.post(url, data=b"x")).status == 400
        assert (await http.post(url, data=b"xx", headers={"X-Session-Id": "stale"})).status == 403
        info["clip"] = "mic"
        assert (await http.post(url, data=track.tobytes())).status == 403
