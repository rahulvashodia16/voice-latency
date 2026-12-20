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
            lengths = {
                "local": 8,
                "browser-adaptive": 8,
                "browser-balanced": 8,
                "browser-large": 8,
                "demo": 8,
                "sip": 3,
                "guests": 3,
            }
            lengths.update(
                {"phone-" + level: 8 for level in ("balanced", "adaptive", "low", "medium", "high","shorter")}
            )
            lengths.update(
                {"browser-context": 8, "phone-context": 8, "parcel-base": 10, "parcel-context": 10}
            )
            lengths.update(
                {
                    "transfer-" + variant: 10
                    for variant in (
                        "base",
                        "prompt",
                        "adapter",
                        "adaptive",
                        "balanced",
                        "large",
                        "context",
                    )
                }
            )
            lengths.update({"pause-" + level: 3 for level in ("adaptive", "balanced", "low", "medium")})
            choices = await page.locator("#call-set option").evaluate_all("opts=>opts.map(o=>o.value)")
            assert set(lengths) == set(choices)
            for group, turns in lengths.items():
                await page.select_option("#call-set", group)
                await page.select_option(
                    "#voices", {"pause-medium": "agent", "pause-low": "caller"}.get(group, "both")
                )
                assert await cards.count() == 2
                for i in range(await cards.count()):
                    card = cards.nth(i)
                    assert await card.locator("button").count() == turns
                    await card.locator("button").nth(turns - 2).click()
                    await page.wait_for_function(
                        "i=>{const a=document.querySelectorAll('#dialogs audio')[i];"
                        "return !a.paused && a.currentTime>2 && a.readyState>=2}",
                        arg=i,
                    )
                    assert await card.locator("audio").evaluate("a=>a.duration>6 && !a.paused")
                    await page.wait_for_function(
                        """([i,turn])=>{
                          const active=document.querySelectorAll('#dialogs button.active')
                          const card=document.querySelectorAll('#dialogs article')[i]
                          return active.length===1 && active[0]===card.querySelectorAll('button')[turn]
                        }""",
                        arg=[i, turns - 2],
                        timeout=3000,
                    )
            await page.click("#review")
            assert await page.evaluate(
                "Array.from(document.querySelectorAll('audio')).every(a=>a.paused)"
            )
        assert not faults
        await b.close()
