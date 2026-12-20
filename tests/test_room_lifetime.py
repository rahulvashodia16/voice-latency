"""Exercise actual subprocess framing on in-memory pipes without a provider."""

import asyncio
import json

import pytest

from control import rooms
from control.pool import CloudPool, NoCapacity


class Peer:
    def __init__(self):
        self.stdin = self
        self.stdout = asyncio.StreamReader()
        self.writes = asyncio.Queue()
        self.returncode = None
        self.permit = asyncio.Event()
        self.permit.set()

    def write(self, raw):
        self.writes.put_nowait(json.loads(raw)["action"])

    async def drain(self):
        await self.permit.wait()

    def feed(self, kind, **values):
        self.stdout.feed_data(
            (json.dumps(dict(event=kind, clock_id="worker", **values)) + "\n").encode()
        )

    def terminate(self):
        self.returncode = -15
        self.stdout.feed_eof()

    async def wait(self):
        return self.returncode


@pytest.mark.asyncio
async def test_cancel_during_start_write_forces_fresh_process():
    worker = rooms.Worker("livekit")
    peer = worker.process = Peer()
    peer.permit.clear()
    async with asyncio.timeout(2):
        task = asyncio.create_task(worker.start(dict(action="start")))
        assert await peer.writes.get() == "start"
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert peer.returncode is not None
        assert worker.process is worker.task is None


@pytest.mark.asyncio
async def test_cancel_during_stop_retains_slot_until_old_reader_exits(monkeypatch, tmp_path):
    monkeypatch.setattr(rooms, "LOCAL", tmp_path)
    pool = CloudPool(1, strategy="assisted")
    pool._live = True
    lab = pool.slots[0]
    monkeypatch.setattr(lab, "_record_usage", lambda events: None)
    lab.active_info = {"session_id": "one"}
    worker = lab.active = lab.workers["livekit"]
    peer = worker.process = Peer()
    try:
        async with asyncio.timeout(3):
            peer.feed("ready")
            await worker.start(dict(action="start"))
            assert await peer.writes.get() == "start"
            stopped = asyncio.create_task(pool.stop("one"))
            assert await peer.writes.get() == "stop"
            for _ in range(2):
                stopped.cancel()
                await asyncio.sleep(0)
                assert pool.available == 0
                with pytest.raises(NoCapacity):
                    await pool.start()
            peer.feed("final", text="first room only")
            peer.feed("done")
            with pytest.raises(asyncio.CancelledError):
                await stopped
            assert pool.available == 1
            assert worker.task is None
            assert not worker.events
            peer.feed("ready")
            await worker.start(dict(action="start"))
            peer.feed("final", text="second room")
            peer.feed("done")
            events = await worker.stop()
            assert [e["text"] for e in events if "text" in e] == ["second room"]
    finally:
        await worker.close()
        lab.budget.close()
