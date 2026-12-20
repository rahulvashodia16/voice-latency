"""Optional preview bookkeeping stays on the microphone clock."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from tests.test_preview_revision import NEW, call, drain, primary
from workers.assisted import Assisted


@pytest.fixture(autouse=True)
def inert(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test")


def records(a, kind):
    return [e.kwargs for e in a.trace.log.call_args_list if e.args[0] == kind]


def feed(source, packets):
    source.ears = SimpleNamespace(
        stdout=SimpleNamespace(
            readline=AsyncMock(
                side_effect=[*(json.dumps(r).encode() for r in packets), b""],
            )
        )
    )
    source._retire_decoder = Mock()
    source.preview_enabled = True


@pytest.mark.asyncio
@pytest.mark.parametrize("first", [None, 9000, 13824])
async def test_revisions_track_their_input_segment_even_after_a_dropped_start(first):
    preview = Assisted(None, Mock(), None)
    preview.count = 32000
    packets = [] if first is None else [["start", "", first]]
    packets.extend([["partial", "previous", 14976], ["partial", "updated", 15488]])
    feed(preview, packets)
    await preview._listen()
    async with asyncio.timeout(0.5):
        if first == 13824:
            _, onset = await preview.receive()
            assert onset["event"] == "start" and onset["sample"] == first
        _, item = await preview.receive()
    assert item["transcript"] == "updated"
    assert item["sample"] == 15488 and item["segment_start_sample"] == first


@pytest.mark.asyncio
async def test_next_segment_has_independent_clock():
    preview = Assisted(None, Mock(), None)
    preview.count = 32640
    feed(
        preview,
        [
            ["start", "", 13824],
            ["partial", "earlier", 14336],
            ["start", "", 15360],
            ["partial", "newer", 15872],
        ],
    )
    await preview._listen()
    async with asyncio.timeout(0.5):
        _, onset = await preview.receive()
        _, reading = await preview.receive()
    assert onset["sample"] == reading["segment_start_sample"] == 15360
    assert reading["transcript"] == "newer"


@pytest.mark.asyncio
async def test_worker_logs_only_consumed_samples_and_primary_coverage():
    async with call("assisted") as (agent, pending):
        agent.propose = Mock()
        feed(
            agent.input,
            [["start", "", 14336], ["partial", "replaced", 14848], ["partial", "latest", 15872]],
        )
        await agent.input._listen()
        await drain(agent, pending)
        primary(agent, "Update", NEW)
        await drain(agent, pending)
        agent.input.emit(dict(event="EagerEndOfTurn", transcript=NEW, turn_index=1))
        await drain(agent, pending)
        (onset,) = records(agent, "preview_onset")
        assert onset["sample"] == 14336 and onset["received_ms"] == 1000
        (observation,) = records(agent, "preview")
        assert observation["text"] == "latest"
        assert observation["sample"] == 15872 and observation["segment_start_sample"] == 14336
        assert observation["received_ms"] == 1000
        assert records(agent, "raw_interim")[-1]["covered_ms"] == 700
        assert records(agent, "proposal")[-1]["covered_ms"] is None
        assert not agent.permission and not agent.final
