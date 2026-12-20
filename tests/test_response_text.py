"""Synthetic message and part integrity on the Responses WebSocket."""

import asyncio
import os
from unittest.mock import MagicMock, patch

import pytest

from tests.test_voice_streams import Session
from workers.adaptive import Adaptive
from workers.response_text import ResponseText
from workers.voice_streams import ProviderFault


def add(p, name, **fields):
    p.observe(dict(type="response." + name, **fields))


def text(phrase):
    return dict(type="output_text", text=phrase, annotations=[])


def assistant(*phrases, name="item"):
    return dict(
        type="message",
        id=name,
        phase="final_answer",
        role="assistant",
        status="completed",
        content=[text(phrase) for phrase in phrases],
    )


def test_multiple_parts_messages_and_reasoning():
    p = ResponseText()
    trace = [
        dict(type="reasoning", summary=[]),
        assistant("Both ", "sides."),
        assistant(" Again.", name="other"),
    ]
    add(p, "output_item.done", item=trace[0], output_index=0)
    add(
        p,
        "content_part.done",
        part=dict(type="reasoning_text", text="hidden"),
        output_index=0,
        content_index=0,
    )
    for i, item in enumerate(trace[1:], 1):
        add(p, "output_item.added", output_index=i, item=dict(item, status="in_progress", content=[]))
        for j, part in enumerate(item["content"]):
            pos = dict(item_id=item["id"], content_index=j, output_index=i)
            add(p, "content_part.added", part=text(""), **pos)
            for c in part["text"]:
                add(p, "output_text.delta", delta=c, **pos)
            add(p, "output_text.done", text=part["text"], **pos)
            add(p, "content_part.done", part=part, **pos)
        add(p, "output_item.done", output_index=i, item=item)
    add(p, "completed", response={"output": trace})


@pytest.mark.parametrize(
    "response",
    [
        {},
        {"status": "completed"},
        {"output": [assistant("Jalapeño", "–17")]},
        {"output_text": "Jalapeño–17"},
    ],
)
def test_compact_stream_preserves_punctuation_and_digits(response):
    p = ResponseText()
    add(p, "output_text.delta", delta="Jalapeño")
    add(p, "output_text.delta", delta="–17")
    add(p, "completed", response=response)


@pytest.mark.parametrize(
    "response",
    [
        {"output": [assistant("17")]},
        {"output": [assistant("−17")]},
        {"output": [assistant(" -17")]},
        {"output": []},
        {"output": None},
        {"output": [dict(assistant("-17"), role="user")]},
        {"output": [dict(assistant("-17"), phase="commentary")]},
        {"output": [dict(assistant("-17"), status="incomplete")]},
        {"output": [dict(assistant("-17"), content=[dict(type="output_text")])]},
        {"output_text": "17"},
    ],
)
def test_no_lossy_normalization_or_nonfinal_message(response):
    p = ResponseText()
    add(p, "output_text.delta", delta="-17")
    with pytest.raises(ProviderFault, match="inconsistent"):
        add(p, "completed", response=response)


@pytest.mark.parametrize(
    "name,fields",
    [
        ("output_text.done", dict(text="different")),
        ("content_part.done", dict(part=text("different"))),
        ("output_text.delta", dict(delta=None)),
        ("output_text.delta", dict(delta="text", content_index=False)),
        ("output_text.delta", dict(delta="text", output_index=[])),
        ("output_item.added", dict(item=dict(type="message", phase="commentary"))),
        ("refusal.done", dict(refusal="private")),
        ("refusal.delta", dict(delta="private")),
        ("content_part.added", dict(part=dict(type="refusal", refusal="private"))),
        ("content_part.done", dict(part=dict(type="refusal", refusal="private"))),
    ],
)
def test_inconsistent_or_refused_event(name, fields):
    p = ResponseText()
    add(p, "output_text.delta", delta="sample")
    with pytest.raises(ProviderFault) as err:
        add(p, name, **fields)
    assert "private" not in str(err.value) and "different" not in str(err.value)


def test_delta_after_finalized_part():
    p = ResponseText()
    pos = dict(output_index=1, content_index=0, item_id="item")
    add(p, "output_text.delta", delta="Yes.", **pos)
    add(p, "output_text.done", text="Yes.", **pos)
    with pytest.raises(ProviderFault):
        add(p, "output_text.delta", delta="No.", **pos)


def test_repeating_syllable_is_not_by_itself_an_error():
    p = ResponseText()
    for i in range(2):
        add(p, "output_text.delta", delta="ma", sequence_number=10 + i * 2)
    add(p, "completed", response=dict(output=[assistant("mama")]))


@pytest.mark.asyncio
async def test_bad_part_blocks_one_intent_while_both_receipts_still_settle():
    meter = MagicMock(admission=None)
    with patch.dict(os.environ, {"OPENAI_API_KEY": "fake", "ELEVENLABS_API_KEY": "fake"}):
        a = Adaptive(Session(), MagicMock(), {"cloud_strategy": "adaptive", "eagerness": "high"}, meter)
    async with a.llm:
        ws = a.llm.ws
        bad = asyncio.create_task(a.is_direct("What is its name?"))
        good = asyncio.create_task(a.is_direct("Where is it?"))
        await ws.sent_count(2)
        one, two = ws.sent
        for sent in ws.sent:
            ws.put(dict(type="response.output_text.delta", stream_id=sent["stream_id"], delta="1"))
        ws.put(dict(type="response.output_text.done", stream_id=one["stream_id"], text="0"))
        assert not await bad
        assert one["stream_id"] in a.llm.pending
        assert a.llm.pending[one["stream_id"]].abandoned
        assert not meter.settle_openai.called
        for sent, phrase in [(two, "1"), (one, "0")]:
            ws.put(
                dict(
                    type="response.completed",
                    stream_id=sent["stream_id"],
                    response=dict(
                        model=sent["model"],
                        output=[assistant(phrase)],
                        usage=dict(input_tokens=12, output_tokens=1),
                    ),
                )
            )
        assert await good
        assert not a.llm.pending and meter.settle_openai.call_count == 2
        assert len(ws.sent) == 2


def test_compact_sequential_parts_allow_optional_done_echo():
    p = ResponseText()
    for phrase in ("One", " two"):
        add(p, "output_text.delta", delta=phrase)
        add(p, "output_text.done", text=phrase)
        add(p, "content_part.done", part=text(phrase))
    add(p, "completed", response=dict(output=[assistant("One", " two")]))


@pytest.mark.parametrize("indexed", [False, True])
def test_final_item_cannot_disagree_when_response_omits_output(indexed):
    p = ResponseText()
    where = {"output_index": 1, "content_index": 0} if indexed else {}
    add(p, "output_text.delta", delta="Here.", **where)
    with pytest.raises(ProviderFault):
        add(p, "output_item.done", item=assistant("There."), output_index=1)


def test_new_content_after_final_item_is_rejected():
    p = ResponseText()
    add(p, "output_text.delta", output_index=0, content_index=0, delta="One.")
    add(p, "output_item.done", item=assistant("One."), output_index=0)
    with pytest.raises(ProviderFault):
        add(p, "output_text.delta", output_index=0, content_index=1, delta="Two.")


def test_empty_delta_cannot_change_a_finished_part():
    p = ResponseText()
    add(p, "output_text.delta", output_index=0, content_index=0, delta="One.")
    add(p, "output_text.done", output_index=0, content_index=0, text="One.")
    add(p, "output_text.delta", output_index=0, content_index=0, delta="")
    add(p, "completed", response={"output": [assistant("One.")]})


@pytest.mark.parametrize(
    "where",
    [
        {"output_index": 2},
        {"output_index": 1, "content_index": 1},
        {},
    ],
)
def test_a_missing_coordinate_cannot_mask_a_bad_part(where):
    p = ResponseText()
    add(p, "output_text.delta", output_index=1, content_index=0, delta="One")
    add(p, "output_text.delta", delta=" more.", **where)
    with pytest.raises(ProviderFault):
        add(p, "output_text.done", text="three.", **where)


def test_unambiguous_completion_with_missing_coordinates_locks_the_part():
    p = ResponseText()
    where = dict(output_index=0, content_index=0)
    add(p, "output_text.delta", delta="Nine.", **where)
    add(p, "output_text.done", text="Nine.")
    with pytest.raises(ProviderFault):
        add(p, "output_text.delta", delta="Ten.", **where)


@pytest.mark.parametrize("where", [{"output_index": 2}, {"content_index": 1}])
def test_a_bad_coordinate_cannot_be_ignored_because_the_other_one_is_missing(where):
    p = ResponseText()
    add(p, "output_text.delta", output_index=1, content_index=0, delta="Nine.")
    with pytest.raises(ProviderFault):
        add(p, "output_text.done", text="Nine.", **where)


@pytest.mark.parametrize(
    "name,fields",
    [
        ("in_progress", dict(response={"id": "foreign"})),
        ("output_text.delta", dict(response_id="foreign", delta="Okay.")),
        ("completed", dict(response={"id": "foreign"})),
        ("completed", dict(response_id="mine", response={"id": "foreign"})),
    ],
)
def test_response_identity_is_per_request(name, fields):
    p = ResponseText()
    add(p, "created", response={"id": "mine"})
    with pytest.raises(ProviderFault):
        add(p, name, **fields)


def test_multiple_identical_items_must_still_have_separate_ids():
    p = ResponseText()
    add(p, "output_text.delta", output_index=0, content_index=0, item_id="a", delta="Two.")
    with pytest.raises(ProviderFault):
        add(p, "output_text.delta", output_index=1, content_index=0, item_id="a", delta="Two.")


def test_same_response_id_on_sparse_events():
    p = ResponseText()
    add(p, "created", response={"id": "a"})
    add(p, "output_text.delta", output_index=0, content_index=0, delta="Nine.")
    add(p, "output_text.done", output_index=0, content_index=0, text="Nine.", response_id="a")
    add(p, "completed", response={"id": "a", "output": [assistant("Nine.")]})
