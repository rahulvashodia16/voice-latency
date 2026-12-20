"""Exercise the compiled call page offline with a real local status endpoint."""

import os
from types import SimpleNamespace

import pytest
from playwright.async_api import async_playwright

from control.app import configure
from control.rooms import child_env
from control.site import Site
from workers.common import LIVE_STRATEGIES


@pytest.mark.asyncio
@pytest.mark.skipif(os.getenv("MEDIA_TEST") != "1", reason="needs built client and Chromium")
async def test_route_and_provider_notice_match_the_enabled_cloud_call():
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=True, executable_path=os.getenv("CHROMIUM_PATH"), env=child_env(),
            args=["--mute-audio", "--use-fake-device-for-media-stream"],
        )
        try:
            for strategy in (*LIVE_STRATEGIES, "raw-rtc"):
                lab = SimpleNamespace(cloud=True, paid=True, pcm=True, cloud_strategy=strategy)
                site = Site()
                configure(site, lab)
                assert not site.serve_fixtures
                async with site:
                    page = await browser.new_page()
                    requests = []
                    page.on("request", lambda req, log=requests: log.append((req.url, req.method)))
                    await page.goto(site.url + "/#benchmark")
                    await page.locator("#notes").wait_for(timeout=5000)
                    assert await page.locator("#call").is_enabled()
                    assert await page.locator("#benchmark").is_hidden()
                    assert await page.locator("#review").is_hidden()
                    assert await page.locator("#calls").is_hidden()
                    assert await page.locator("#worker option").count() == 2
                    assert await page.locator("#clip option").count() == 0
                    assert all(
                        url.startswith(site.url + "/") and method == "GET" and "/fixtures/" not in url
                        for url, method in requests
                    )
                    for selector in ("#policy", "#mode"):
                        text = await page.text_content(selector)
                        assert "OpenAI" in text
                        assert ("Deepgram" in text) == (
                            strategy in {"overlap", "adaptive", "assisted", "local-voice"}
                        )
                        assert ("ElevenLabs" in text) == (strategy in {"overlap", "adaptive", "assisted"})
                    assert (await page.request.get(site.url + "/fixtures/index.json")).status == 404
                    assert await (await page.request.get(site.url + "/api/report")).json() == []
                    await page.close()
        finally:
            await browser.close()
