"""Local admission is shared across separate worker connections, with no credentials."""

import asyncio
from unittest.mock import MagicMock

import pytest

from control.admission import Admission, Limit, Pressure, RecordedMeter
from control.budget import CloudMeter
from tests.test_voice_streams import Session, collect
from workers.voice_streams import Channel, ProviderFault


@pytest.fixture
def shared(tmp_path):
    a, b = (CloudMeter(tmp_path / "room.sqlite") for _ in range(2))
    limits = {"openai": Limit(3, 4, 1, 12)}
    now = [40.0]
    try:
        yield (
            tuple(Admission(s.db, MagicMock(), limits=limits, clock=lambda: now[0]) for s in (a, b)),
            now,
        )
    finally:
        a.close()
        b.close()


def test_two_workers_cannot_spend_recovery_slot_on_drafts(shared):
    (a, b), now = shared
    first = a.request("openai", optional=True)
    other = b.request("openai", optional=True)
    with pytest.raises(Pressure):
        a.request("openai", optional=True)
    third = b.request("openai", optional=False)
    with pytest.raises(Pressure):
        a.request("openai", optional=False)
    other.finish(certain=False)
    third.finish(certain=True)
    first.finish(certain=True)
    with pytest.raises(Pressure):
        b.request("openai", optional=True)
    b.request("openai", optional=False).finish(certain=True)
    with pytest.raises(Pressure):
        b.request("openai", optional=False)
    now[0] += 2
    assert b.snapshot("openai") == dict(active=1, recent=0)
    now[0] += 12
    assert b.snapshot("openai") == dict(active=0, recent=0)


@pytest.mark.asyncio
async def test_abandoned_lane_holds_shared_permit_until_actual_terminal(shared):
    (a, b), _ = shared
    c = Channel(Session(), "openai", "", {})
    c.admission = a
    async with c:
        ws = c.ws
        task = asyncio.create_task(collect(c))
        await ws.sent_count(1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert b.snapshot("openai")["active"] == 1
        ws.put(dict(stream_id=ws.sent[0]["stream_id"], type="response.completed"))
        async with asyncio.timeout(1):
            while c.pending:
                await asyncio.sleep(0)
        assert b.snapshot("openai")["active"] == 0
        task = asyncio.create_task(collect(c))
        await ws.sent_count(2)
        ws.put(None)
        with pytest.raises(ProviderFault):
            await task
    assert b.snapshot("openai")["active"] == 1


def test_conservative_receipts_preserve_unknown_exposure(tmp_path):
    trace = MagicMock()
    m = RecordedMeter(tmp_path / "cost.sqlite", trace)
    try:
        a = m.reserve("openai", 120, "private")
        m.reserve("openai", 90, "unsettled")
        m.reserve("elevenlabs", 200, "speech")
        m.reserve("deepgram", 50, "recognition")
        m.settle_openai(a, 120, 16)
        m.settle_openai(a, 120, 0)
        m.settle_openai(a, 120, 4)
        assert m.total() == dict(openai=106, elevenlabs=200, deepgram=50)
        assert m.ledger() == dict(
            openai=dict(reserved=210, posted=16, unresolved=90),
            elevenlabs=dict(reserved=200, posted=0, unresolved=200),
            deepgram=dict(reserved=50, posted=0, unresolved=50),
        )
    finally:
        m.close()
    trace.log.assert_called()


@pytest.mark.parametrize("deleted", [True, False])
def test_recognition_cannot_revive_a_lost_lease(shared, deleted):
    (a, b), now = shared
    expired = a.request("openai")
    now[0] += 43
    if deleted:
        with b.db:
            b.db.execute("DELETE FROM voice_slots WHERE slot=?", (expired.row,))
    live = b.request("openai")
    with pytest.raises(Pressure):
        a.renew(expired)
    expired.finish(certain=False)
    assert b.snapshot("openai")["active"] == 1
    b.renew(live)
    assert not live.closed
