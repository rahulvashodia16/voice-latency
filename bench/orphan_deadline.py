"""Fixed arrivals across the 12 s deadline of a canceled OpenAI request.

Exercise the production Channel reader, timers, receipts and Admission ledger.
All traffic is in memory. The loop jumps to each scheduled event. No model,
server, real-time measurement, API key or persistent ledger is involved.
"""

import asyncio
import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

from control.admission import Admission, optional_work
from workers.voice_streams import Channel, ProviderFault

CASES = (
    "early",
    "silent",
    "pre_token",
    "late_error",
    "late_done",
    "both_silent",
    "cancel",
    "ledger_error",
)


class VirtualLoop(asyncio.BaseEventLoop):
    """Run callbacks and timers only. There is no I/O poller or wakeup socket."""

    def __init__(self):
        super().__init__()
        self._selector = self
        self.now = 0.0
        self.errors = []
        self.set_exception_handler(lambda _, context: self.errors.append(context))

    def time(self):
        return self.now

    def select(self, timeout):
        if timeout is None or self.now + timeout > 60:
            raise AssertionError("Unresolved replay task")
        self.now += timeout
        return ()

    def _process_events(self, events):
        assert not events


class Wire:
    def __init__(self):
        self.closed = False
        self.sent = []
        self.inbox = asyncio.Queue()

    async def send_json(self, request):
        assert not self.closed
        self.sent.append(request["stream_id"])

    def __aiter__(self):
        return self

    async def __anext__(self):
        event = await self.inbox.get()
        return SimpleNamespace(json=lambda: event)

    def emit(self, index, kind, **fields):
        event = dict(stream_id=self.sent[index], type="response." + kind, **fields)
        self.inbox.put_nowait(event)

    async def close(self):
        self.closed = True


class Session:
    async def ws_connect(self, *args, **kwargs):
        return Wire()


class Trace:
    def __init__(self):
        self.ends = []

    def log(self, event, **fields):
        if event == "permit_end":
            self.ends.append((fields["permit"], fields["certain"]))


async def at(due):
    delay = due - asyncio.get_running_loop().time()
    if delay < 0:
        raise AssertionError("Arrival schedule slipped")
    await asyncio.sleep(delay)


async def scenario(db, case):
    if case not in CASES:
        raise ValueError("Unknown fault")
    loop = asyncio.get_running_loop()
    trace = Trace()
    receipts = {}
    status = {}
    output = {}
    starts = {}
    ends = {}

    def channel():
        stream = Channel(Session(), "openai", "", {})
        stream.admission = Admission(db, trace, clock=loop.time)
        return stream

    async def consume(stream, name, due, private=False):
        await at(due)
        starts[name] = loop.time()
        flag = optional_work.set(private)
        output[name] = ""

        def receipt(event):
            if name in receipts:
                raise AssertionError("Duplicate terminal")
            receipts[name] = event["type"]

        try:
            async for part in stream.request({}, receipt=receipt):
                output[name] += part.get("delta", "")
            status[name] = "done"
        except ProviderFault as error:
            status[name] = str(error)
        except asyncio.CancelledError:
            status[name] = "canceled"
            raise
        finally:
            ends[name] = loop.time()
            optional_work.reset(flag)

    async with channel() as text, channel() as peer:
        wire, other = text.ws, peer.ws
        # Schedule every offer independently of all earlier outcomes. The
        # second channel shares the ledger and never shares the first reader.
        old = asyncio.create_task(consume(text, "old", 0.0, private=True))
        correction = asyncio.create_task(consume(text, "correction", 11.75))
        neighbor = asyncio.create_task(consume(peer, "peer", 11.8))
        fresh = asyncio.create_task(consume(text, "fresh", 45.0))
        await at(0.1)
        old.cancel()
        await at(11.875)
        assert len(wire.sent) == 2 and wire.sent[0] != wire.sent[1]
        assert text.pending[wire.sent[0]].abandoned
        assert peer.admission.snapshot("openai")["active"] == 3
        if case != "pre_token":
            wire.emit(1, "output_text.delta", delta="Use ")
        if case == "early":
            wire.emit(0, "completed")
        if case == "ledger_error":

            def reject(permit):
                raise sqlite3.OperationalError("unavailable")

            text.admission.renew = reject
        await at(12.025)
        held = peer.admission.snapshot("openai")["active"]
        pending = len(text.pending)
        if case in {"late_done", "late_error"}:
            wire.emit(0, "output_text.delta", delta="discarded")
            if case == "late_done":
                wire.emit(0, "completed")
            else:
                wire.emit(0, "failed", error={"code": "server_error"})
        await at(12.05)
        other.emit(0, "output_text.delta", delta="independent")
        other.emit(0, "completed")
        if case == "cancel":
            correction.cancel()
        elif case != "both_silent":
            wire.emit(1, "output_text.delta", delta="Use east." if case == "pre_token" else "east.")
            wire.emit(1, "completed")
        await at(12.1)
        active_after = peer.admission.snapshot("openai")["active"]
        await at(32.10)
        active_at_32 = peer.admission.snapshot("openai")["active"]
        await at(44.0)
        after_cooldown = peer.admission.snapshot("openai")
        pending_after = len(text.pending) + len(peer.pending)
        await at(45.1)
        text.ws.emit(-1, "output_text.delta", delta="fresh")
        text.ws.emit(-1, "completed")
        tasks = (old, correction, neighbor, fresh)
        await asyncio.gather(*tasks, return_exceptions=True)
        for task in tasks:
            if not task.cancelled():
                task.result()
        assert not peer.pending and not text.pending
        assert peer.admission.snapshot("openai")["active"] == 0
    return dict(
        case=case,
        starts=starts,
        ends=ends,
        status=status,
        output=output,
        receipts=receipts,
        permit_ends=sorted(trace.ends),
        active_at_expiry=held,
        pending_at_expiry=pending,
        active_after_reply=active_after,
        active_at_32=active_at_32,
        after_cooldown=after_cooldown,
        pending_after_cooldown=pending_after,
    )


def replay(case):
    with closing(VirtualLoop()) as loop, closing(sqlite3.connect(":memory:")) as db:
        row = loop.run_until_complete(scenario(db, case))
        loop.run_until_complete(loop.shutdown_asyncgens())
        if loop.errors or asyncio.all_tasks(loop):
            raise AssertionError("Uncaught callback or leaked task")
        return row


if __name__ == "__main__":
    print(json.dumps([replay(case) for case in CASES], indent=2, sort_keys=True))
