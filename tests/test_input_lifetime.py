"""Recognizers share resources, but previews are strictly best effort."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from control.admission import Pressure
from workers.voice_input import Flux, Input
from workers.voice_streams import ProviderFault


@pytest.mark.asyncio
async def test_primary_events_survive_an_unbounded_preview_burst():
    stream = Input(None, MagicMock(), None)
    for i in range(180):
        stream.emit(dict(event="partial", transcript=str(i)), "local")
    stream.emit(dict(event="StartOfTurn", turn_index=3))
    stream.emit(dict(event="EndOfTurn", turn_index=3))
    async with asyncio.timeout(1):
        for kind in ["StartOfTurn", "EndOfTurn"]:
            source, event = await stream.receive()
            assert (source, event["event"]) == ("primary", kind)
    assert not stream.failed
    assert stream.inbox.empty()


@pytest.mark.asyncio
async def test_preview_cannot_hold_a_covered_final_hostage():
    stream = Flux(None, MagicMock(), None)
    stream.primary = AsyncMock()
    stream.turn = 3
    stream.emit(dict(event="Update", transcript="a revision"), "secondary")
    assert await stream.force(3)
    stream.emit(dict(event="Update", turn_index=3))
    assert not await stream.force(3)


@pytest.mark.asyncio
async def test_refused_recognition_costs_no_reservation():
    session, meter = AsyncMock(), MagicMock()
    meter.admission.request.side_effect = Pressure("capacity")
    stream = Flux(session, MagicMock(), meter)
    with pytest.raises(ProviderFault):
        await stream.start()
    session.ws_connect.assert_not_awaited()
    meter.reserve.assert_not_called()


class Wire:
    def __init__(self, code=1000, accepted=True):
        self.code = code
        self.close_code = None
        self.closed = False
        self.accepted = accepted
        self.finished = asyncio.Event()

    async def send_bytes(self, data):
        pass

    async def receive_json(self):
        return {"type": "Connected" if self.accepted else "Error"}

    async def close(self):
        self.closed = True
        self.close_code = self.code
        self.finished.set()

    def exception(self):
        return None

    async def __aiter__(self):
        await self.finished.wait()
        if False:
            yield None


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [1000, 1006, None])
async def test_only_admitted_socket_is_metered_and_close_requires_ack(monkeypatch, code):
    monkeypatch.setenv("DEEPGRAM_API_KEY", "test-only")
    s, m = AsyncMock(), MagicMock()
    permit = MagicMock()
    m.admission.request.side_effect = [permit, Pressure("no preview")]
    s.ws_connect.return_value = Wire(code)
    inp = Flux(s, MagicMock(), m)
    await inp.start()
    assert not inp.preview_enabled
    await inp.send(bytes(640))
    await inp.close()
    assert [call.args[:2] for call in m.reserve.call_args_list] == [("deepgram", 20_000)]
    permit.finish.assert_called_once_with(certain=code == 1000)


@pytest.mark.asyncio
async def test_failed_secondary_is_retired_while_primary_still_works(monkeypatch):
    monkeypatch.setenv("DEEPGRAM_API_KEY", "test-only")
    s, m = AsyncMock(), MagicMock()
    primary, spare = MagicMock(), MagicMock()
    m.admission.request.side_effect = [primary, spare]
    s.ws_connect.side_effect = [Wire(), Wire(1006, False)]
    inp = Flux(s, MagicMock(), m)
    try:
        await inp.start()
        spare.finish.assert_called_once_with(certain=False)
        assert list(inp.permits.values()) == [primary]
        await inp.send(bytes(640))
        assert not inp.preview_enabled
    finally:
        await inp.close()
    primary.finish.assert_called_once_with(certain=True)
    assert spare.finish.call_count == 1


@pytest.mark.asyncio
async def test_preflight_ledger_failure_releases_unsubmitted_socket_without_cooldown():
    s, m = AsyncMock(), MagicMock()
    m.reserve.side_effect = ValueError("budget")
    inp = Flux(s, MagicMock(), m)
    with pytest.raises(ValueError):
        await inp.start()
    s.ws_connect.assert_not_awaited()
    m.admission.request.return_value.finish.assert_called_once_with(certain=True)


@pytest.mark.asyncio
async def test_private_preview_ignores_stale_onsets_and_hypotheses():
    import json

    from workers.assisted import Assisted

    preview = Assisted(None, MagicMock(), None)
    preview.count = 64000
    preview.preview_enabled = True
    preview.ears = MagicMock()
    preview.ears.stdout.readline = AsyncMock(
        side_effect=[
            json.dumps(("start", "", 1000)),
            json.dumps(("partial", "expired", 4000)),
            json.dumps(("start", "", 31500)),
            json.dumps(("partial", "current", 31600)),
            "",
        ]
    )
    await preview._listen()
    async with asyncio.timeout(1):
        assert (await preview.receive())[1]["sample"] == 31500
        assert (await preview.receive())[1]["transcript"] == "current"
    assert len([c for c in preview.trace.log.call_args_list if c.args[0] == "preview_dropped"]) == 2


def test_disconnect_requires_sent_request_that_has_not_completed():
    from bench.concurrent import pending_sends

    events = [dict(event="draft_request"), dict(event="permit_begin", permit=2)]
    assert not pending_sends(events)
    events.extend(
        [
            dict(event="provider_sent", permit=1, provider="deepgram", ns=50),
            dict(event="provider_sent", permit=2, provider="openai", ns=90),
        ]
    )
    assert pending_sends(events) == {2: 90}
    events.append(dict(event="permit_end", permit=2))
    assert not pending_sends(events)


@pytest.mark.asyncio
async def test_only_one_unaddressed_force_can_be_in_flight_per_primary_turn():
    stream = Flux(None, MagicMock(), None)
    stream.turn, stream.primary = 5, AsyncMock()
    busy, release = asyncio.Event(), asyncio.Event()

    async def before_ack(packet):
        busy.set()
        await release.wait()

    stream.primary.send_json.side_effect = before_ack
    first = asyncio.create_task(stream.force(5))
    try:
        await asyncio.wait_for(busy.wait(), 1)
        stream.emit(dict(event="TurnResumed", turn_index=5))
        source, item = await stream.receive()
        assert source == "primary" and item["event"] == "TurnResumed"
        assert not await asyncio.wait_for(stream.force(5), 0.25)
    finally:
        release.set()
        assert await first
    assert not await stream.force(5)
    stream.ended, stream.turn = 5, 6
    assert not await stream.force(5)
    stream.emit(dict(event="Update", turn_index=6))
    assert not await stream.force(6)
    await stream.receive()
    assert await stream.force(6)
    assert stream.primary.send_json.await_count == 2


@pytest.mark.asyncio
async def test_ambiguous_send_failure_is_not_retried_into_the_next_phrase():
    stream = Flux(None, MagicMock(), None)
    stream.turn, stream.primary = 0, AsyncMock()
    stream.primary.send_json.side_effect = OSError("uncertain delivery")
    with pytest.raises(OSError):
        await stream.force(0)
    stream.primary.send_json.side_effect = None
    assert not await stream.force(0)
    stream.ended, stream.turn = 0, 1
    assert await stream.force(1)

