from collections import Counter
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from bench.flash_mode import PHRASES, measure, plan
from workers.voice_streams import ProviderFault


def test_complete_phrases_in_balanced_reversed_pairs():
    sample = plan(181044)
    assert sample == plan(181044)
    assert len(sample) == 4 * len(PHRASES)
    for block in (1, 2):
        group = [s for s in sample if s["block"] == block]
        for a, b in zip(group[::2], group[1::2], strict=True):
            assert a["arm"] != b["arm"] and a["text"] == b["text"]
            assert a["index"] == b["index"]
        assert set(Counter(s["arm"] for s in group[::2]).values()) == {len(PHRASES) // 2}
    assert len({(s["arm"], s["index"], s["position"]) for s in sample}) == len(sample)


@pytest.mark.asyncio
async def test_first_nonempty_block_can_be_quiet(tmp_path, monkeypatch):
    async def chunks(phrase):
        yield b""
        yield np.array([-140, 140], dtype="<i2").tobytes()
        yield np.array([-170, 0], dtype="<i2").tobytes()

    clock = iter([1.0, 1.1, 1.3, 1.5])
    monkeypatch.setattr("bench.flash_mode.time", SimpleNamespace(monotonic=lambda: next(clock)))
    dest = tmp_path / "raw.flac"
    row = await measure(SimpleNamespace(chunks=chunks), "example", dest)
    assert row["first_ms"] == 100 and row["ready_ms"] == 300 and row["done_ms"] == 500
    assert sf.read(dest, dtype="int16")[0].tolist() == [-140, 140, -170, 0]


@pytest.mark.asyncio
@pytest.mark.parametrize("block", [b"", b"\x01", bytes(160)])
async def test_invalid_or_inaudible_output_fails(tmp_path, block):
    async def chunks(phrase):
        yield block

    with pytest.raises(ProviderFault):
        await measure(SimpleNamespace(chunks=chunks), "example", tmp_path / "bad.flac")
