"""Drive the full browser UI through a real room. The microphone is a local oscillator."""

import asyncio
import os
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf
from playwright.async_api import async_playwright

from bench.peer import Peer
from control.app import configure
from control.rooms import Lab, child_env
from control.site import Site
from workers import grammar


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.getenv("MEDIA_TEST") != "1", reason="requires Chromium, built client and livekit-server"
)
@pytest.mark.parametrize("end", ["button", "quota", "local"])
async def test_stop_releases_capture_and_export_preserves_both_tracks(tmp_path, end):
    local = end == "local"
    async with Lab() as lab, async_playwright() as pw:
        room = "test-capture"
        identity = "caller"
        keys = dict(room=room, url=lab.url, token=lab.token(room, identity), seconds=15)
        agent = dict(room=room, url=lab.url, token=lab.token(room, "probe"))

        async def start(**config):
            assert config["worker"] == "livekit" and config["history"] == ""
            assert config["condition"] == "live"
            assert config["eagerness"] == ("low" if local else "medium")
            assert config["notes"] == "Open weekends"
            assert config.get("training")==("conversation" if local else None)
            return keys

        async def stop(requested):
            assert requested == room
            return []

        # The controller fixture supplies test room tokens. No model worker or provider is launched.
        source = SimpleNamespace(
            paid=not local,
            local=local,
            has_training_choice=local,
            start=start,
            stop=stop,
            active=SimpleNamespace(events=[]),
            active_info=dict(session_id=room),
        )
        site = Site()
        configure(site, source)
        async with site:
            browser = await pw.chromium.launch(
                headless=True,
                executable_path=os.getenv("CHROMIUM_PATH"),
                env=child_env(),
                args=[
                    "--mute-audio",
                    "--use-fake-device-for-media-stream",
                    "--autoplay-policy=no-user-gesture-required",
                ],
            )
            page = await browser.new_page()
            timings = []
            page.on(
                "request",
                lambda r: (
                    timings.append(r.url) if r.url.endswith(("/api/onset", "/api/start")) else None
                ),
            )
            # A slow settings response must not revert the first navigation.
            waiting, release = asyncio.Event(), asyncio.Event()

            async def delayed_status(route):
                waiting.set()
                await release.wait()
                await route.continue_()

            if end == "button":
                await page.route("**/api/status", delayed_status)
            await page.goto(site.url)
            if end == "button":
                try:
                    await asyncio.wait_for(waiting.wait(), 5)
                    assert await page.locator("#benchmark").is_disabled()
                    assert await page.locator("#live").is_disabled()
                    assert await page.locator("#call").is_disabled()
                finally:
                    release.set()
            if local:
                await page.wait_for_selector("#notes")
                assert await page.locator("#benchmark").is_hidden()
                assert await page.locator("#worker option").count() == 2
                assert not await page.locator("#clip option").count()
                assert await page.locator("#setting").input_value() == "balanced"
                guarded = page.locator('#setting option[value="direct-guarded"]')
                assert await guarded.count() == int(grammar.available())
                if grammar.available():
                    await page.select_option("#setting", "direct-guarded")
                    assert await page.locator("#setting").input_value() == "direct-guarded"
                    await page.select_option("#setting", "balanced")
            else:
                await page.locator("#benchmark").click()
                assert await page.locator("#recording-option").is_visible()
                assert not await page.locator("#clip option[value=mic]").count()
                assert await page.locator("#notes-option").is_hidden()
            await page.locator("#live").click()
            await page.fill("#notes", "Open weekends")
            await page.evaluate("""()=>{navigator.mediaDevices.getUserMedia=async()=>{
                throw new DOMException('No', 'NotAllowedError')
            }}""")
            await page.click("#call")
            await page.wait_for_selector("#notice")
            assert "microphone access" in await page.inner_text("#notice")
            assert not timings
            await page.evaluate("""()=>{
              navigator.mediaDevices.getUserMedia=async()=>{
                const ctx=window.testContext=new AudioContext()
                const mic=ctx.createMediaStreamDestination()
                const source=window.oscillator=ctx.createOscillator()
                const gain=window.inputGain=ctx.createGain()
                gain.gain.value=0
                source.connect(gain).connect(mic)
                source.start()
                await ctx.resume()
                window.testTrack=mic.stream.getAudioTracks()[0]
                return mic.stream
              }
            }""")
            await page.locator("#live").click()
            assert await page.locator("#recording-option").is_hidden()
            assert await page.locator("#notes-option").is_visible()
            if local:
                assert await page.locator("#training").input_value()==""
                await page.select_option("#training","conversation")
                await page.select_option("#setting", "low")
            await page.locator("#call").click()
            async with asyncio.timeout(15), Peer(agent) as peer:
                await page.wait_for_function(
                    "document.querySelector('#phase').textContent==='Listening'"
                )
                await asyncio.sleep(0.2)
                await page.evaluate("inputGain.gain.value=0.12")
                await page.wait_for_function("document.querySelector('#in').value>0.01")
                assert list(peer.room.remote_participants) == [identity]
                if local:
                    await asyncio.sleep(0.15)
                    await page.evaluate("oscillator.stop()")
                    await page.wait_for_function("document.querySelector('#in').value<0.001")
                    await asyncio.sleep(0.3)
                for offset in range(0, 8000, 320):
                    tone = np.sin(2 * np.pi * 660 * np.arange(offset, offset + 320) / 16000)
                    await peer.put((tone * 8000).astype("<i2").tobytes())
                    await asyncio.sleep(0.02)
                await page.wait_for_function("document.querySelector('#out').value>0.01")
                if end == "quota":
                    source.active_info["reason"] = "A provider ran out of credits."
                else:
                    await page.locator("#call").click()
                await page.wait_for_selector("#save", timeout=4500)
                if end == "quota":
                    assert "credits" in await page.inner_text("#notice")
                assert await page.evaluate("testTrack.readyState") == "ended"
                async with page.expect_download() as event:
                    await page.locator("#save").click()
                path = tmp_path / "take.wav"
                await (await event.value).save_as(path)
                recorded, sr = sf.read(path)
                assert sr == 48000 and recorded.shape[1] == 2
                assert np.all(np.std(recorded, axis=0) > 0.01)
                assert timings == [site.url + "/api/start"]
                if local:
                    from bench.scoring import speech_regions

                    end_frame = speech_regions(recorded[:, 0], sr)[-1][1]
                    first = speech_regions(recorded[:, 1], sr)[0][0]
                    gap = int((await page.inner_text("#timing")).split()[-2].replace(",", ""))
                    assert abs(gap - (first - end_frame) / 48) < 24
                else:
                    assert await page.locator("#timing").is_hidden()
                await page.evaluate("testContext.close()")
            await browser.close()
