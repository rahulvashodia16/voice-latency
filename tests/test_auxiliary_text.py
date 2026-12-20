"""Synthetic delegate or repeat requests cannot trust a contradicted text stream."""

import asyncio

import pytest

from control.admission import RecordedMeter
from tests.test_duplex_voice import Stub, Trace, session, transcript
from tests.test_missed import FRESH, QUESTION, call

pytestmark = pytest.mark.asyncio
MODES = ["valid", "part", "refusal", "terminal", "missing_event", "other_model", "truncated"]


class Backend:
    def __init__(self, mode):
        self.mode = mode
        self.requests = 0
        self.closed = 0

    async def request(self, body, *, before_send):
        self.requests += 1
        receipt = before_send()
        try:
            yield {"type": "response.output_text.delta", "delta": QUESTION}
            if self.mode == "refusal":
                yield {"type": "response.refusal.delta", "delta": "secret-text"}
            yield {
                "type": "response.output_text.done",
                "text": "secret-text" if self.mode == "part" else QUESTION,
            }
            response = dict(
                status="incomplete" if self.mode == "truncated" else "completed",
                model="foreign" if self.mode == "other_model" else body["model"],
                usage=dict(input_tokens=20, output_tokens=5),
                output_text="secret-text" if self.mode == "terminal" else QUESTION,
            )
            end = dict(type="response.completed", response=response)
            receipt(end)
            if self.mode != "missing_event":
                yield end
        finally:
            self.closed += 1


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("strategy", ["adaptive", "assisted"])
async def test_no_repeat_synthesis_on_disputed_prompt(monkeypatch, mode, strategy):
    async with call(monkeypatch, strategy=strategy) as c:
        ticket = await c.ticket()
        backend = Backend(mode)
        c.agent.llm.request = backend.request
        ticket.start()
        await c.idle()
        assert backend.requests == backend.closed == 1
        if mode == "valid":
            assert c.spoken == [(QUESTION, True)] and b"".join(c.frames) == FRESH
        else:
            assert not c.spoken and not c.frames
            assert "secret-text" not in str(c.logs)
        assert c.agent._missed is None
        assert c.agent.history == [{"role": "assistant", "content": "SECRET HISTORY"}]


@pytest.mark.parametrize("mode", MODES)
async def test_delegate_forwards_only_verified_output(tmp_path, mode):
    meter = RecordedMeter(tmp_path / "test.sqlite", Trace())
    voice, ws = session(meter), Stub()
    await voice.start(ws)
    backend = Backend(mode)
    voice.backend = backend
    try:
        voice.accept(transcript("Please explain."))
        voice.accept(dict(type="session.delegation.created", delegation=dict(id="job", target="client")))
        await asyncio.gather(*voice.jobs)
        replies = [r for r in ws.sent if r["type"] == "session.commentary.append"]
        if mode == "valid":
            assert not voice.fault and [r["content"] for r in replies] == [QUESTION]
        else:
            assert voice.fault and not replies
            assert "secret-text" not in str(voice.records)
        assert backend.requests == backend.closed == 1
    finally:
        await voice.finish()
        meter.close()
