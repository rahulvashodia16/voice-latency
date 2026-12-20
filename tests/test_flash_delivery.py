"""Test the outgoing request, audio framing, allocation and cleanup without a service."""

from collections import Counter
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from bench.flash_delivery import Stream, schedule
from workers.voice_streams import ProviderFault


def test_pairs_and_charged_warmups():
    rows = schedule(5)
    assert rows == schedule(5)
    assert Counter(x["arm"] for x in rows if x["warmup"]) == {"http": 2, "socket": 2}
    measured = [x for x in rows if not x["warmup"]]
    for s, t in zip(measured[::2], measured[1::2], strict=True):
        assert s["block"] == t["block"]
        assert s["index"] == t["index"]
        assert s["text"] == t["text"]
        assert s["arm"] != t["arm"]
    assert len({(x["index"], x["position"], x["arm"]) for x in measured}) == len(measured)


async def invoke(monkeypatch, actions, payload, status=200, allow=True, mime="audio/pcm"):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "example")

    def reserve(*args):
        actions.append(args)
        if not allow:
            raise RuntimeError("refused")

    def permit(provider):
        assert provider == "elevenlabs"
        return SimpleNamespace(finish=lambda certain: actions.append(certain))

    meter = SimpleNamespace(admission=SimpleNamespace(request=permit), reserve=reserve)

    async def read():
        for chunk in payload:
            yield chunk

    @asynccontextmanager
    async def post(url, **options):
        assert url == f"https://api.elevenlabs.io/v1/text-to-speech/{Stream.voice}/stream"
        assert options["params"] == dict(output_format="pcm_24000")
        assert options["json"] == dict(
            text="hello ", model_id=Stream.model, apply_text_normalization="on"
        )
        assert not options["allow_redirects"]
        assert options["headers"] == {"xi-api-key": "example"}
        actions.append("sent")
        yield SimpleNamespace(status=status, content_type=mime, content=SimpleNamespace(iter_any=read))

    talker = Stream(SimpleNamespace(post=post), meter)
    return [part async for part in talker.chunks("hello")]


@pytest.mark.asyncio
async def test_split_samples(monkeypatch):
    actions = []
    assert await invoke(monkeypatch, actions, [b"a", b"bcd", b"e", b"f"]) == [b"abcd", b"ef"]
    assert actions == [("elevenlabs", 1260, Stream.model), "sent", True]


@pytest.mark.asyncio
async def test_rejected_before_send(monkeypatch):
    actions = []
    with pytest.raises(RuntimeError, match="refused"):
        await invoke(monkeypatch, actions, [], allow=False)
    assert actions == [("elevenlabs", 1260, Stream.model), True]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload,kwargs,certain",
    [([b"a"], {}, True), ([], dict(status=401), False), ([], dict(mime="text/html"), False)],
)
async def test_reject_unsafe_output(monkeypatch, payload, kwargs, certain):
    actions = []
    with pytest.raises(ProviderFault):
        await invoke(monkeypatch, actions, payload, **kwargs)
    assert actions[-1] is certain
