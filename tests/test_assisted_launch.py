"""The experimental launcher must never attach to an unrelated voice mode."""

from types import SimpleNamespace

import aiohttp
import pytest

from control.app import configure
from control.site import Site


@pytest.mark.asyncio
@pytest.mark.parametrize("strategy,preview", [("assisted", "v2-retry"), ("overlap", None)])
async def test_status_identifies_the_private_recognizer_without_exposing_notes(strategy, preview):
    site = Site()
    lab = SimpleNamespace(
        paid=True,
        cloud=True,
        cloud_strategy=strategy,
        pcm=True,
        preview_asr=preview,
        notes="private caller notes",
    )
    configure(site, lab)
    async with site, aiohttp.ClientSession() as client:
        async with client.get(site.url + "/api/status") as response:
            data = await response.json()
    assert data["strategy"] == strategy and data["preview_asr"] == preview
    assert data["cloud"] and data["pcm"] and not data["clips"] and not data["rehearsals"]
    assert "private caller notes" not in str(data)
