"""Unmodified Chromium in an isolated temporary profile. No personal browser state."""

from __future__ import annotations

import asyncio
import os
from contextlib import AsyncExitStack

import numpy as np
from aiohttp import web
from playwright.async_api import async_playwright

from control.rooms import child_env
from control.site import Site


class Browser:
    def __init__(self):
        self.stack = AsyncExitStack()
        self.data = None
        self.session = None
        self.errors = []

    async def sink(self, request):
        if request.headers.get("X-Experiment") != self.session or not self.session:
            raise web.HTTPForbidden()
        raw = await request.read()
        if not raw or len(raw) % 4:
            raise web.HTTPBadRequest()
        self.data = np.frombuffer(raw, "<i2").reshape(-1, 2)
        return web.Response(status=204)

    async def __aenter__(self):
        try:
            self.site = Site()
            self.site.app.router.add_post("/capture", self.sink)
            await self.stack.enter_async_context(self.site)
            p = await self.stack.enter_async_context(async_playwright())
            self.browser = await p.chromium.launch(
                headless=True,
                executable_path=os.getenv("CHROMIUM_PATH"),
                env=child_env(),
                args=[
                    "--autoplay-policy=no-user-gesture-required",
                    "--disable-background-timer-throttling",
                    "--disable-renderer-backgrounding",
                ],
            )
            self.stack.push_async_callback(self.browser.close)
            self.page = await self.browser.new_page()
            self.page.on("pageerror", lambda error: self.errors.append(type(error).__name__))
            await self.page.goto(self.site.url + "/?bench")
            await self.page.wait_for_function("typeof window.measure==='function'", timeout=6000)
            return self
        except BaseException:
            await self.stack.aclose()
            raise

    async def capture(self, info, clip, end, *, gap=None, interrupt=None):
        self.session = info["room"] if info else "calibration"
        payload = {"clip": clip, "end": end}
        if gap is not None:
            payload["gap"] = gap
        if info:
            payload["endpoint"] = info
        if interrupt:
            payload["interrupt"] = interrupt
        self.data = None
        try:
            async with asyncio.timeout(26):
                meta = await self.page.evaluate("o => window.measure(o)", payload)
        finally:
            self.session = None
        if self.data is None or self.data.shape != (meta["samples"], 2):
            raise ValueError("invalid audio capture")
        return meta, self.data

    async def __aexit__(self, *args):
        await self.stack.aclose()
