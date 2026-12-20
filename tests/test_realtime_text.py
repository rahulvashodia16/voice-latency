"""Synthetic event sequences. No sockets, user content or provider credentials."""

from types import SimpleNamespace

import pytest

from bench.realtime_text import (
    RealtimeText,
    check_terminal,
    cost,
    design,
    measure,
    packet,
    summarize,
)


def offer():
    return dict(
        uid="frozen",
        index=1,
        arm="mini",
        notes="This note belongs to one conversation.",
        history=[dict(role="user", content="Hello"), dict(role="assistant", content="Good morning")],
        text="Do you know?",
    )


def terminal(body="An answer."):
    return dict(
        type="response.done",
        response=dict(
            id="response1",
            status="completed",
            metadata={"job": "frozen"},
            output=[
                dict(role="assistant", type="message", content=[dict(type="output_text", text=body)])
            ],
            usage=dict(input_tokens=20, output_tokens=10),
        ),
    )


def delta(value):
    return dict(type="response.output_text.delta", response_id="response1", delta=value)


def created():
    return dict(type="response.created", response=dict(id="response1", metadata={"job": "frozen"}))


class Fake:
    def __init__(self, events):
        self.events = list(events)
        self.closed = False
        self.log = []
        self.admission = self

    def request(self, provider):
        assert provider == "openai"
        self.log.append("permit")
        return SimpleNamespace(finish=lambda **data: self.log.append(data["certain"]))

    def reserve(self, provider, held, detail):
        assert provider == "openai" and held > 36
        self.log.append("reserve")
        return 17

    def settle_openai(self, row, held, used):
        assert row == 17 and 0 < used <= held
        self.log.append(used)

    async def send_json(self, body):
        assert self.log == ["permit", "reserve"]
        self.log.append("send")

    async def receive_json(self):
        return self.events.pop(0)


def test_text_only_and_same_visible_messages():
    o = offer()
    response = packet(o)["response"]
    assert response["output_modalities"] == ["text"]
    assert response["conversation"] == "none"
    assert response["instructions"].endswith(o["notes"])
    assert response["input"][1]["content"] == [dict(type="output_text", text="Good morning")]
    assert response["input"][-1]["content"][0]["text"] == o["text"]
    assert response["max_output_tokens"] == 256


def test_usage_upper_bound_and_rounding():
    assert cost("mini", 20, 10) == 36 and cost("mini", 1, 1) == 3
    assert cost("large", 20, 10) == 320
    for n, m in ((0, 1), (False, 3), (5, 257), (1, -1), (100001, 2)):
        with pytest.raises(ValueError):
            cost("mini", n, m)


@pytest.mark.asyncio
async def test_ordered_single_response():
    f = Fake([created(), delta("An "), delta("answer."), terminal()])
    client = RealtimeText(None, "mini")
    client.ws = f
    result = await measure(client, f, offer())
    assert result["answer"] == "An answer." and not result["problem"]
    assert 0 <= result["first_ms"] <= result["unit_ms"] <= result["elapsed_ms"]
    assert f.log == ["permit", "reserve", "send", 36, True]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "problem", ["foreign", "unfinished", "audio", "mixed", "metadata", "drift", "duplicate"]
)
async def test_invalid_replies_never_get_scored_or_refunded(problem):
    end = terminal()
    start = created()
    changes = [delta("An answer.")]
    if problem == "foreign":
        changes[0]["response_id"] = "other"
    elif problem == "unfinished":
        end["response"]["status"] = "incomplete"
    elif problem == "audio":
        changes.insert(0, dict(type="response.output_audio.delta", response_id="response1"))
    elif problem == "mixed":
        end["response"]["usage"]["output_token_details"] = dict(audio_tokens=1)
    elif problem == "metadata":
        start["response"]["metadata"]["job"] = "other"
    elif problem == "duplicate":
        changes.insert(0, start)
    else:
        changes[0]["delta"] = "Other words."
    f = Fake([start, *changes, end])
    client = RealtimeText(None, "mini")
    client.ws = f
    result = await measure(client, f, offer())
    assert not result["answer"] and result["problem"] and f.log == ["permit", "reserve", "send", False]


def test_terminal_checks_identity():
    with pytest.raises(ValueError):
        check_terminal(terminal()["response"], "other", "frozen", "An answer.", 1000)


def test_design_blind_and_balanced():
    from collections import Counter

    frozen, _, _ = design()
    offers = frozen["offers"]
    assert len(offers) == 144 and "reference" not in offers[0]
    variants = Counter(tuple(x["arm"] for x in offers[i : i + 3]) for i in range(0, len(offers), 3))
    assert len(variants) == 6 and set(variants.values()) == {8}
    with pytest.raises(ValueError):
        list(summarize([]))
