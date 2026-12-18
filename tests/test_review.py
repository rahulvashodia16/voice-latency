import asyncio
import os

import pytest
from playwright.async_api import async_playwright

from control.rooms import ROOT, child_env


@pytest.mark.asyncio
@pytest.mark.skipif(os.environ.get("MEDIA_TEST") != "1", reason="requires built results and Chromium")
async def test_standalone_no_network_and_all_recordings_play():
    path = ROOT / "results/Listen.html"
    assert path.exists()
    async with async_playwright() as pw:
        b = await pw.chromium.launch(
            headless=True,
            executable_path=os.getenv("CHROMIUM_PATH"),
            env=child_env(),
            args=["--mute-audio"],
        )
        page = await b.new_page()
        faults = []
        page.on("pageerror", lambda e: faults.append(str(e)))
        page.on("request", lambda req: faults.append(req.url) if req.url.startswith("http") else None)
        await page.goto(path.as_uri(), wait_until="load")
        await page.wait_for_selector("#observations", timeout=6000)
        assert await page.locator("#live").is_hidden()
        for width in (1360, 390):
            await page.set_viewport_size({"width": width, "height": 900})
            assert await page.evaluate("document.documentElement.scrollWidth") <= width
        for n in range(await page.locator("#experiment option").count()):
            await page.select_option("#experiment", index=n)
            for i in range(await page.locator("#trial option").count()):
                await page.select_option("#trial", index=i)
                async with asyncio.timeout(5):
                    played = await page.locator("#sound").evaluate(
                        "async a=>{await a.play(); a.pause(); return a.duration>0 && a.readyState>=2}"
                    )
                assert played
        if await page.locator("#calls").is_visible():
            await page.click("#calls")
            cards = page.locator("#dialogs article")
            assert await cards.count() >= 2
            for i in range(await cards.count()):
                card = cards.nth(i)
                assert await card.locator("button").count() == 3
                await card.locator("button").nth(1).click()
                await page.wait_for_function(
                    "()=>Array.from(document.querySelectorAll('#dialogs audio')).some(a=>!a.paused && a.currentTime > 2)"
                )
                assert await card.locator("audio").evaluate("a=>a.duration>6 && !a.paused")
            await page.click("#review")
            assert await page.evaluate(
                "Array.from(document.querySelectorAll('audio')).every(a=>a.paused)"
            )
        assert not faults
        await b.close()
