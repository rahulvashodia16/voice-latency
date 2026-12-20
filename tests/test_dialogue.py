import asyncio
import base64

import numpy as np
import pytest

from bench.dialogue import RATE, check, converse, setup, wire


class AI:
    def __init__(self):
        self.sent = []
        self.incoming = []
        self.audio = np.full(3200, 2300, dtype="<i2")

    async def send_json(self, obj):
        self.sent.append(obj)
        if obj["type"] == "session.update":
            self.incoming.append(
                dict(type="session.updated", session=dict(model="test", **obj["session"]))
            )
        if obj["type"] == "response.create":
            self.incoming.extend(
                [
                    dict(
                        type="response.output_audio.delta",
                        delta=base64.b64encode(wire(self.audio)).decode(),
                    ),
                    dict(
                        type="response.output_audio_transcript.done", transcript="A follow-up question?"
                    ),
                    dict(type="response.done", response=dict(status="completed")),
                ]
            )

    async def close(self):
        self.closed = True

    async def receive_json(self):
        return self.incoming.pop(0)


class Phone:
    async def stream(self, pcm, advance):
        last = 0
        for now in range(160, len(pcm), 160):
            if np.any(pcm[now - 160 : now, 0]):
                pcm[now + 3840 : now + 4000, 1] = -2600
                last = now + 4000
            if advance(now, last):
                return pcm[:now]
            await asyncio.sleep(0)
        raise TimeoutError


@pytest.mark.asyncio
async def test_only_received_audio_can_inform_followups():
    ai = AI()
    assert (await setup(ai))["codec"] == "PCMU"
    turns = []
    async with asyncio.timeout(1) as deadline:
        pcm = await converse(Phone(), ai, turns, np.zeros((RATE * 24, 2), "<i2"), deadline)
        assert ai.closed and deadline.when() is None
    record = dict(
        network=dict(auth=True, bye_ok=True, codec="PCMU", down=20), turns=turns, answers=["1", "2", "3"]
    )
    check(pcm, record)
    assert pcm.shape[0] < 24 * RATE
    assert [m["type"] for m in ai.sent[1:]] == ["response.create"] + [
        "input_audio_buffer.append",
        "input_audio_buffer.commit",
        "response.create",
    ] * 2
    for msg, turn in zip([ai.sent[2], ai.sent[5]], turns[:2], strict=True):
        a, b = turn["sent_frames"]
        assert base64.b64decode(msg["audio"]) == wire(pcm[a:b, 1])
        assert turn["first_audio_ms"] == 100
    pcm[turns[0]["first_frame"], 1] = 0
    with pytest.raises(ValueError, match="does not match"):
        check(pcm, record)


@pytest.mark.asyncio
async def test_cloud_visitor_has_no_agent_answers_or_fixed_questions():
    from bench.dialogue import BEGIN, FOLLOW, GOAL, OPEN, VISITOR, ask

    visitor = AI()
    await setup(visitor, VISITOR)
    await ask(visitor, None, goal=VISITOR, opening=BEGIN)
    await ask(visitor, wire(visitor.audio), goal=VISITOR, opening=BEGIN)
    prompts = [m["response"]["instructions"] for m in visitor.sent if m["type"] == "response.create"]
    assert prompts == [VISITOR + BEGIN, VISITOR + FOLLOW]
    assert OPEN not in str(visitor.sent) and GOAL not in str(visitor.sent)
