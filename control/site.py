"""Loopback only. No untrusted hosts, cross-origin writes or serving the project root."""

import os
from pathlib import Path

from aiohttp import web

from control.rooms import ROOT, port


@web.middleware
async def local(request, handler):
    host = request.app[HOST]
    if request.host != host:
        raise web.HTTPForbidden()
    if request.method != "GET" and request.headers.get("Origin") != f"http://{host}":
        raise web.HTTPForbidden()
    response = await handler(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


HOST = web.AppKey("host", str)


class Site:
    def __init__(self, p=0):
        self.port = p or port()
        self.host = f"127.0.0.1:{self.port}"
        self.url = f"http://{self.host}"
        self.app = web.Application(middlewares=[local], client_max_size=10 * 1024**2)
        self.app[HOST] = self.host
        self.runner = web.AppRunner(self.app, access_log=None)
        self.dist = Path(os.getenv("VOICE_CLIENT_DIST", ROOT / "client/dist"))
        self.serve_fixtures = True

    async def __aenter__(self):
        async def home(_):
            return web.FileResponse(self.dist / "index.html")

        self.app.router.add_get("/", home)
        if self.serve_fixtures:
            self.app.router.add_static("/fixtures/", ROOT / "bench/fixtures")
        self.app.router.add_static("/", self.dist)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", self.port).start()
        return self

    async def __aexit__(self, *args):
        await self.runner.cleanup()
