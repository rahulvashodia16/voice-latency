"""Text-transport economics and isolation, no provider access."""

import json
from collections import Counter
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from bench import text_delivery as d
from control.admission import RecordedMeter
from workers.voice_streams import ProviderFault


def test_permutations_and_one_dry_start_per_arm():
    rows = d.schedule(4)
    assert rows == d.schedule(4) and rows != d.schedule(5)
    assert len({r["uid"] for r in rows}) == len(rows)
    assert Counter(s["arm"] for s in rows if s["warmup"]) == Counter(d.ARMS)
    count = Counter((s["position"], s["arm"]) for s in rows if not s["warmup"])
    assert len(count) == 9 and set(count.values()) == {len(d.ITEMS) // 3}


def test_prepare_knows_only_call_context():
    prefix = d.preparation("Kiosks open late.")
    answer, logical = d.continuation("Kiosks open late.", "When do kiosks open?", "never_save")
    plain, _ = d.continuation("Kiosks open late.", "When do kiosks open?")
    assert plain == logical
    assert answer["previous_response_id"] == "never_save"
    assert not prefix["generate"] and not prefix["store"] and not answer["store"]
    assert prefix["input"] + answer["input"] == logical["input"]
    assert "When" not in json.dumps(prefix) and "never_save" not in json.dumps(logical)
    assert not {"generate", "previous_response_id", "stream_id"}.intersection(logical)
    with pytest.raises(ValueError):
        d.continuation("", "example", "")


async def lines(data):
    for line in data.splitlines(keepends=True):
        yield line


@pytest.mark.asyncio
async def test_sse_frame_and_comment_and_last_line():
    raw = b': beat\r\nevent: response.created\ndata: {"type":\ndata: "response.created"}\n\ndata: {"type":"response.completed"}\n'
    items = [v async for v in d.events(lines(raw))]
    assert items == [{"type": "response.created"}, {"type": "response.completed"}]
    assert [v async for v in d.events(lines(b"data: [DONE]\r\n\r\n"))] == []
    with pytest.raises(ProviderFault):
        [v async for v in d.events(lines(b"data: " + b"x" * (2**20)))]


def test_resume_starts_count_even_without_terminal():
    offers = d.schedule(8)
    rec = [dict(state="started", uid=offers[0]["uid"]), dict(state="started", uid=offers[1]["uid"])]
    assert d.resume_index(rec, offers) == 2
    rec.append(dict(state="failed", uid=offers[1]["uid"]))
    assert d.resume_index(rec, offers) == 2
    with pytest.raises(ValueError):
        d.resume_index(rec + rec[-1:], offers)
    with pytest.raises(ValueError):
        d.resume_index(rec[1:], offers)


def terminal(model, output=4):
    return dict(
        type="response.completed",
        response=dict(
            id="transient_only",
            model=model,
            service_tier="default",
            usage=dict(input_tokens=333, output_tokens=output),
        ),
    )


class Fake:
    ws = object()

    def __init__(self, bad=False):
        self.sent = []
        self.bad = bad

    async def request(self, body, before_send):
        receipt = before_send()
        self.sent.append(body)
        prep = "generate" in body
        if not prep or self.bad:
            yield {"type": "response.output_text.delta", "delta": "An answer."}
        event = terminal(body["model"], 0 if prep else 4)
        receipt(event)
        yield event


@pytest.mark.asyncio
async def test_chain_reserved_in_full_and_never_persisted(tmp_path):
    meter = RecordedMeter(tmp_path / "bill.db", d.Trace())
    try:
        data = (tmp_path / "audit").open("w")
        item = next(x for x in d.schedule(8) if x["arm"] == "fork")
        chan = Fake()
        assert await d.attempt(item, None, chan, dict(reused=0, connected=0), meter, data)
        assert len(chan.sent) == len(meter.reservations) == 2
        assert "transient_only" not in (tmp_path / "audit").read_text()
        initial, result = [json.loads(line) for line in (tmp_path / "audit").read_text().splitlines()]
        assert initial["state"] == "started" and result["state"] == "completed"
        assert result["preparation"]["estimated_micros"] > 0
        assert result["answer"]["estimated_micros"] > 0
        assert (
            result["preparation"]["estimated_micros"] + result["answer"]["estimated_micros"]
            == meter.total()["openai"]
        )
        assert result["answer"]["text"] == "An answer."
        assert "text" not in result["preparation"]
        failed = Fake(bad=True)
        assert not await d.attempt(item, None, failed, dict(reused=0, connected=0), meter, data)
        assert len(failed.sent) == 1
    finally:
        data.close()
        meter.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("complete,status", [(True, 200), (False, 200), (False, 503)])
async def test_http_has_no_lane_or_implicit_success(tmp_path, monkeypatch, complete, status):
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    meter = RecordedMeter(tmp_path / "bill.db", d.Trace())

    @asynccontextmanager
    async def post(url, **kwargs):
        body = kwargs["json"]
        assert not kwargs["allow_redirects"]
        assert body["stream"] and "stream_id" not in body
        result = [dict(type="response.output_text.delta", delta="All set.")]
        if complete:
            result.append(terminal(body["model"]))
        raw = "".join("data: " + json.dumps(e) + "\n\n" for e in result).encode()
        yield SimpleNamespace(status=status, content_type="text/event-stream", content=lines(raw))

    try:
        item = next(x for x in d.schedule(8) if x["arm"] == "http")
        data = (tmp_path / "audit").open("w")
        result = await d.attempt(
            item, SimpleNamespace(post=post), Fake(), dict(reused=0, connected=0), meter, data
        )
        assert result == complete
        assert len(meter.reservations) == 1
        assert bool(meter.admission.snapshot("openai")["active"]) != complete
        if not complete:
            assert "All set." not in (tmp_path / "audit").read_text()
    finally:
        data.close()
        meter.close()
