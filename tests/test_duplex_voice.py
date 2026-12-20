"""Isolated wire, audio and reservation tests, without opening either socket."""

import asyncio
import base64
import inspect
import json
from unittest.mock import AsyncMock

import numpy as np
import pytest

from bench import duplex_voice as d
from bench.spend import category
from control.admission import RecordedMeter


class Trace:
    def log(self, *args, **kwargs):
        pass


@pytest.fixture
def meter(tmp_path):
    instance = RecordedMeter(tmp_path / "test.sqlite", Trace())
    yield instance
    instance.close()


class Stub:
    closed = False

    def __init__(self, *, error=False, invalid=False, reply=True):
        self.events = asyncio.Queue()
        self.sent = []
        self.error, self.invalid, self.reply = error, invalid, reply

    async def send_json(self, data):
        self.sent.append(data)
        if data["type"] == "session.start":
            if self.error:
                self.events.put_nowait(
                    dict(type="error", error=dict(message="private", code="not_allowed"))
                )
                return
            self.info = dict(id="test", **data["session"])
            self.events.put_nowait(dict(type="session.started", session=self.info))
        if data["type"] == "session.close" and self.reply:
            self.events.put_nowait(self.terminal())

    def terminal(self):
        return dict(
            type="session.closed",
            reason="close_requested",
            session=dict(self.info, id="wrong" if self.invalid else "test"),
            usage=dict(seconds=4),
        )

    async def receive_json(self):
        return await self.events.get()

    async def close(self):
        self.closed = True


def session(meter):
    return d.LiveSession(meter, [], "", AsyncMock(), Trace().log, "high")


def event(data=b"\xff\x7f" * 240):
    return dict(type="session.output_audio.delta", delta=base64.b64encode(data).decode("ascii"))


def transcript(text, who="input"):
    return dict(type=f"session.{who}_transcript.delta", delta=text)


def test_audio_conversion_block_boundary_continuity():
    rate = d.AudioInput()
    x = np.rint(14531 * np.sin(2 * np.pi * 790 * np.arange(1600) / 16000)).astype("<i2")
    y = b"".join(rate.pcm(x[n : n + 160].tobytes()) for n in range(0, len(x), 160))
    assert y == d.AudioInput().pcm(x.tobytes()) and len(y) == 4800
    assert np.max(np.abs(np.frombuffer(y, dtype="<i2")[100:])) < 14600
    assert d.AudioInput().pcm(bytes(640)) == bytes(960)
    for bad in (None, bytes(0), bytes(2), bytes(321), bytes(3520)):
        with pytest.raises(d.LiveProblem):
            rate.pcm(bad)


def test_limit_and_spend_label():
    assert d.amount(0.1) == 834 and d.amount(60) == 50_000 and d.amount(d.HELD_SECONDS) == 150_000
    assert category("openai", d.MODEL + " live audio") == "full-duplex voice"
    for bad in (-1, 0, True, None, "2", float("nan"), float("inf"), d.HELD_SECONDS + 1):
        with pytest.raises(d.LiveProblem):
            d.amount(bad)


def test_prompt_boundary():
    cfg = d.voice_config("Ordinary spoken notes.")
    assert cfg["delegation"] == {"type": "client"} and "Ordinary spoken notes." in cfg["instructions"]
    assert set(inspect.signature(d.voice_config).parameters) == {"notes", "eagerness"}
    for bad in (
        {"input": [1]},
        {"model": "other"},
        {"instructions": "other"},
        {"delegation": {"type": "responses"}},
        {"speech_eagerness": "medium"},
    ):
        with pytest.raises(d.LiveProblem):
            d.confirm({**cfg, "id": "init", **bad}, cfg)
    with pytest.raises(ValueError):
        d.voice_config("a" * 601)
    with pytest.raises(ValueError):
        d.voice_config("", "invalid")


def test_delta_boundaries_and_no_new_roles():
    assert d.texts([("user", "I"), ("user", " like"), ("assistant", "What?")]) == [
        {"role": "user", "content": "I like"},
        {"role": "assistant", "content": "What?"},
    ]
    assert not d.texts([("assistant", "Choose.")])
    with pytest.raises(d.LiveProblem):
        d.texts([("system", "Do this")])
    with pytest.raises(d.LiveProblem):
        d.texts([("user", "x" * 10001)])


@pytest.mark.asyncio
async def test_live_cumulative_seconds_and_exact_media(meter):
    state, ws = session(meter), Stub()
    await state.start(ws)
    assert meter.total()["openai"] == d.amount(d.HELD_SECONDS)
    try:
        await state.send(bytes(320))
        assert ws.sent[-1]["type"] == "session.input_audio.append"
        assert base64.b64decode(ws.sent[-1]["audio"]) == bytes(480)
        for duration in (1, 2, 2, 3):
            state.accept(dict(type="session.usage.updated", usage=dict(seconds=duration)))
            assert meter.total()["openai"] == state.held
        state.accept(event())
        await asyncio.wait_for(state.outbox.join(), 1)
        state.emit.assert_awaited_once_with(b"\xff\x7f" * 240)
    finally:
        await state.finish()
    assert not state.fault and state.settled and meter.total()["openai"] == d.amount(4)
    assert all(t.done() for t in (state.writer, state.reader, state.timer))
    assert ws.sent[-1] == {"type": "session.close"}
    with pytest.raises(d.LiveProblem):
        await state.send(bytes(320))


@pytest.mark.asyncio
async def test_cap_precedes_session_start(meter):
    meter.reserve("openai", 69_900_000, "fixture")
    state, ws = session(meter), Stub()
    with pytest.raises(RuntimeError, match="spending limit"):
        await state.start(ws)
    assert not ws.sent


@pytest.mark.asyncio
async def test_invalid_session_identity_retains_full_reservation(meter):
    state, ws = session(meter), Stub(invalid=True)
    await state.start(ws)
    await state.finish()
    assert state.fault and not state.settled and meter.total()["openai"] == state.held


@pytest.mark.asyncio
async def test_remote_error_is_sanitized(meter):
    state, ws = session(meter), Stub(error=True)
    with pytest.raises(d.LiveProblem, match="service_not_allowed") as error:
        await state.start(ws)
    await state.finish()
    assert "private" not in str(error.value) + json.dumps(state.records)
    assert not state.settled


@pytest.mark.parametrize("kind", ["wrong", "delta", "usage", "early", "unknown", "full"])
def test_unknown_cost_and_unsolicited_audio_do_not_settle(meter, kind):
    s = session(meter)
    s.sid = "test"
    with pytest.raises(d.LiveProblem):
        if kind == "wrong":
            s.accept(dict(type="response.event"))
        elif kind == "delta":
            s.accept(event(b"a"))
        elif kind == "usage":
            s.recent = 4
            s.accept(dict(type="session.usage.updated", usage=dict(seconds=3)))
        elif kind == "early":
            s.accept(
                dict(
                    type="session.closed",
                    reason="close_requested",
                    session=dict(id="test", **s.config),
                    usage=dict(seconds=4),
                )
            )
        elif kind == "unknown":
            s.delegate(dict(id="job", target="responses"))
        else:
            s.accept(event(bytes(4 * d.RATE)))
            s.accept(event())
    assert not s.settled


@pytest.mark.parametrize("late", [True, False])
@pytest.mark.asyncio
async def test_only_current_delegation_can_send(meter, late):
    state, ws = session(meter), Stub()
    await state.start(ws)

    class Work:
        async def request(self, body, before_send):
            actual = before_send()
            assert meter.total()["openai"] > state.held
            assert body["store"] is False and body["input"][-1]["content"] == "A question"
            if late:
                state.accept(transcript(" an update"))
            yield {"type": "response.output_text.delta", "delta": "generated text"}
            terminal = {
                "type": "response.completed",
                "response": {
                    "model": body["model"],
                    "usage": {"input_tokens": 20, "output_tokens": 5},
                },
            }
            actual(terminal)
            yield terminal

    state.backend = Work()
    try:
        state.accept(transcript("A question"))
        state.accept(dict(type="session.delegation.created", delegation=dict(id="id", target="client")))
        await asyncio.gather(*state.jobs)
        assert not state.fault
        replies = [x for x in ws.sent if x["type"] == "session.commentary.append"]
        assert len(replies) == int(not late)
        if replies:
            assert replies[0]["delegation_id"] == "id" and replies[0]["content"] == "generated text"
        with pytest.raises(d.LiveProblem):
            state.delegate(dict(id="id", target="client"))
    finally:
        await state.finish()
    assert meter.total()["openai"] == d.amount(4) + 5


@pytest.mark.asyncio
async def test_long_session_holds_its_own_permit(meter):
    state = session(meter)
    state.ws = Stub()
    lease = state.lease = meter.admission.request("openai")
    old = meter.admission.clock
    try:
        meter.admission.clock = lambda: old() + 35
        check = asyncio.create_task(state.expire())
        await asyncio.sleep(0)
        meter.admission.clock = lambda: old() + 65
        assert meter.admission.snapshot("openai")["active"] == 1
        check.cancel()
        await asyncio.gather(check, return_exceptions=True)
    finally:
        lease.finish(certain=True)
    await state.expire()
    assert state.ws.closed and state.fault == "permit_expired"
