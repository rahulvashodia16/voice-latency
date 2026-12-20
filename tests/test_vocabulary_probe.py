"""Exercise the probe with synthetic local audio and a fake provider only."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
import soundfile as sf

from bench import vocabulary_probe as probe


class Wire:
    def __init__(self, *, reject=False):
        self.reject = reject
        self.control, self.audio = [], bytearray()
        self.played, self.stopped = asyncio.Event(), asyncio.Event()
        self.closed, self.close_code = False, 1000

    async def receive_json(self):
        if not self.control:
            return {"type": "Connected", "models": ["mock-primary"]}
        if self.reject:
            return {"type": "ConfigureFailure", "description": "private-error"}
        return {"type": "ConfigureSuccess", "keyterms": self.control[0]["keyterms"]}

    async def send_json(self, value):
        self.control.append(value)

    async def send_bytes(self, frame):
        self.audio.extend(frame)
        if any(frame):
            self.played.set()

    async def __aiter__(self):
        await self.played.wait()
        yield SimpleNamespace(
            json=lambda: dict(event="EndOfTurn", transcript="a result", trigger="model")
        )
        await self.stopped.wait()

    async def close(self):
        self.closed = True
        self.stopped.set()

    def exception(self):
        return None


@pytest.fixture
def setup(tmp_path, monkeypatch):
    folder = tmp_path / "audio"
    folder.mkdir()
    sf.write(folder / "private-file-name.wav", np.zeros(320, dtype=np.int16), 16000)
    sf.write(folder / "other.flac", np.ones(320, dtype=np.int16), 16000)
    terms = tmp_path / "terms"
    terms.write_text("CatalogMarker\nAnotherTerm\n")
    monkeypatch.setattr(probe, "LEDGER", tmp_path / "meter")
    monkeypatch.setattr(probe, "LEAD_MS", 20)
    monkeypatch.setattr(probe, "TAIL_MS", 20)
    monkeypatch.setattr(probe, "DRAIN_MS", 40)
    monkeypatch.setenv("DEEPGRAM_API_KEY", "fake-private-key")
    monkeypatch.setattr(
        probe.aiohttp, "ClientSession", MagicMock(side_effect=AssertionError("no network"))
    )
    return folder, tmp_path / "results.jsonl", terms


@pytest.mark.asyncio
async def test_dry_run_skips_connections_ledger_and_output(setup):
    await probe.run(*setup, "assisted", 6, False)
    assert not setup[1].exists() and not probe.LEDGER.exists()
    probe.aiohttp.ClientSession.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("strategy", ["assisted", "adaptive"])
async def test_probe_actual_primary_path_balanced_arms_and_silence(setup, monkeypatch, strategy):
    wires = [Wire() for _ in range(4)]
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.ws_connect.side_effect = wires
    monkeypatch.setattr(probe.aiohttp, "ClientSession", MagicMock(return_value=client))
    await probe.run(*setup, strategy, 91, True)
    text = setup[1].read_text()
    assert setup[1].stat().st_mode & 0o077 == 0
    assert all(
        x not in text for x in ("CatalogMarker", "AnotherTerm", "fake-private-key", "private-file-name")
    )
    plan, *records = map(json.loads, text.splitlines())
    assert plan["order"][0]["enabled"] != plan["order"][2]["enabled"]
    assert all(r["state"] == "started" for r in records[::2])
    finals = records[1::2]
    assert len(finals) == client.ws_connect.await_count == 4
    assert sorted(len(r["finals"]) for r in finals) == [0, 0, 1, 1]
    for i in (0, 2):
        assert wires[i].audio == wires[i + 1].audio
        assert finals[i]["pcm"] == finals[i + 1]["pcm"]
        assert finals[i]["enabled"] != finals[i + 1]["enabled"]
    for wire, row in zip(wires, finals, strict=True):
        assert row["state"] == "recorded" and row["certain_close"] and row["reserved_micros"] == 20000
        assert row.get("acknowledged", False) is row["enabled"]
        expected = [{"type": "Configure", "keyterms": ["CatalogMarker", "AnotherTerm"]}]
        assert wire.control == (expected if row["enabled"] else [])
        assert row["offset_ms"] == (40 if strategy == "adaptive" else 0)
    with pytest.raises(FileExistsError):
        await probe.run(*setup, strategy, 91, True)
    assert client.ws_connect.await_count == 4


@pytest.mark.asyncio
async def test_probe_stops_without_retry_when_first_ack_fails(setup, monkeypatch):
    wire = Wire(reject=True)
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.ws_connect.return_value = wire
    monkeypatch.setattr(probe.aiohttp, "ClientSession", MagicMock(return_value=client))
    audio, _ = probe.clips(setup[0])
    seed = next(n for n in range(20) if probe.schedule(audio, n)[0]["enabled"])
    with pytest.raises(SystemExit, match="failed offer"):
        await probe.run(*setup, "assisted", seed, True)
    assert client.ws_connect.await_count == 1 and not wire.audio and wire.closed
    text = setup[1].read_text()
    assert "private-error" not in text
    row = json.loads(text.splitlines()[-1])
    assert row["state"] == "failed" and row["reserved_micros"] == 20000 and not row["acknowledged"]


def test_duplicate_audio_under_a_different_name_is_rejected(setup):
    sf.write(setup[0] / "copy.flac", np.zeros(320, dtype=np.int16), 16000)
    with pytest.raises(ValueError, match="Duplicate PCM"):
        probe.clips(setup[0])
