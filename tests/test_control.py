import aiohttp
import pytest

from control.app import configure, visible
from control.site import Site
from control.rooms import Lab


@pytest.mark.asyncio
async def test_replay_only_and_local_origin():
    server=Site()
    configure(server)
    async with server, aiohttp.ClientSession() as client:
        url=server.url
        info=await client.get(url+"/api/status")
        data=await info.json()
        assert not data["paid"] and len(data["clips"])>=36
        assert "token" not in str(data)
        bad=await client.get(url+"/api/report",headers={"Host":"elsewhere.test"})
        assert bad.status==403
        for origin in ("https://example.org",url):
            r=await client.post(url+"/api/start",json={},headers={"Origin":origin})
            assert r.status==403
        assert (await client.get(url+"/.env")).status==404


@pytest.mark.asyncio
async def test_budget_cannot_be_reached_by_malformed_start():
    server=Site()
    lab=Lab(paid=True)
    try:
        configure(server,lab)
        async with server, aiohttp.ClientSession(headers={"Origin":server.url}) as http:
            url=server.url+"/api/start"
            params=dict(worker="pipecat",condition="A",clip="dev-short-01",eagerness="high")
            for invalid in ({"condition":"D"},{"clip":"../.env"},{"worker":"root"},
                            {"history":"override"},{"eagerness":[]},{"clip":"interrupt"}):
                assert (await http.post(url,json={**params,**invalid})).status==400
            assert lab.active is None
    finally:
        lab.budget.close()


def test_session_view_cannot_leak_config():
    events=[dict(event="config",token="secret"),dict(event="final",text="Question",token="secret")]
    assert visible(events)==[{"event":"final","text":"Question"}]
