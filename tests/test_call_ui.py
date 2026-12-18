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


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.getenv("MEDIA_TEST") != "1", reason="requires Chromium, built client and livekit-server"
)
async def test_stop_releases_capture_and_export_preserves_both_tracks(tmp_path):
    async with Lab() as lab, async_playwright() as pw:
        room = "test-capture"
        identity = "caller"
        keys = dict(room=room, url=lab.url, token=lab.token(room, identity), seconds=15)
        agent = dict(room=room, url=lab.url, token=lab.token(room, "probe"))

        async def start(**config):
            assert config["worker"] == "livekit" and config["history"] == ""
            return keys

        async def stop(requested):
            assert requested == room
            return []

        # The controller fixture supplies test room tokens. No model worker or provider is launched.
        source = SimpleNamespace(
            paid=True,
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
            page.on("request", lambda r: timings.append(r.url) if r.url.endswith("/api/onset") else None)
            await page.goto(site.url)
            await page.evaluate("""()=>{
              navigator.mediaDevices.getUserMedia=async()=>{
                const ctx=window.testContext=new AudioContext()
                const mic=ctx.createMediaStreamDestination()
                const source=ctx.createOscillator()
                const gain=ctx.createGain()
                gain.gain.value=.12
                source.connect(gain).connect(mic)
                source.start()
                await ctx.resume()
                window.testTrack=mic.stream.getAudioTracks()[0]
                return mic.stream
              }
            }""")
            await page.locator("#live").click()
            await page.select_option("#clip", "mic")
            await page.locator("#call").click()
            async with asyncio.timeout(15), Peer(agent) as peer:
                await page.wait_for_function("document.querySelector('#in').value>0.01")
                assert list(peer.room.remote_participants) == [identity]
                for offset in range(0, 8000, 320):
                    tone = np.sin(2 * np.pi * 660 * np.arange(offset, offset + 320) / 16000)
                    await peer.put((tone * 8000).astype("<i2").tobytes())
                    await asyncio.sleep(0.02)
                await page.wait_for_function("document.querySelector('#out').value>0.01")
                await page.locator("#call").click()
                await page.wait_for_selector("#save", timeout=4500)
                assert await page.evaluate("testTrack.readyState") == "ended"
                async with page.expect_download() as event:
                    await page.locator("#save").click()
                path = tmp_path / "take.wav"
                await (await event.value).save_as(path)
                recorded, sr = sf.read(path)
                assert sr == 48000 and recorded.shape[1] == 2
                assert np.all(np.std(recorded, axis=0) > 0.01)
                assert not timings and await page.locator("#timing").is_hidden()
                await page.evaluate("testContext.close()")
            await browser.close()
