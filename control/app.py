"""Local review and live microphone UI. Read-only unless the operator uses --paid."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import AsyncExitStack
import json

from aiohttp import web

from bench.fixtures import FIXTURES
from control.rooms import ROOT, Lab
from control.site import Site

RESULTS=ROOT/"results"


def visible(events):
    return [{k:e[k] for k in ("event","text","state","kind") if k in e} for e in events
            if e["event"] in {"state","interim","final","answer","error","provider_error","generated"}]


def configure(site,lab=None):
    index=json.loads((FIXTURES/"index.json").read_text())
    index.update(json.loads((FIXTURES/"extra.json").read_text()))

    async def info(_):
        return web.json_response(dict(paid=bool(lab and lab.paid),
            clips={k:dict(text=v["text"],end=v["end"],history=v["history"])
                   for k,v in index.items() if k!="interrupt"}))

    async def json_body(request,keys):
        if not lab or not lab.paid:
            raise web.HTTPForbidden(text="Live sessions are disabled.")
        if request.content_type!="application/json" or (request.content_length or 0)>1024:
            raise web.HTTPBadRequest(text="Invalid session settings.")
        try:
            params=await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text="Invalid JSON.") from None
        if not isinstance(params,dict) or set(params)!=set(keys) or not all(isinstance(v,str) for v in params.values()):
            raise web.HTTPBadRequest(text="Invalid session settings.")
        return params

    async def start(request):
        params=await json_body(request,["worker","condition","eagerness","clip"])
        clip=params.pop("clip")
        if clip!="mic" and (clip not in index or clip=="interrupt"):
            raise web.HTTPBadRequest(text="Unknown clip.")
        try:
            endpoint=await lab.start(**params,history=index[clip]["history"] if clip!="mic" else "")
        except ValueError as exc:
            raise web.HTTPBadRequest(text=str(exc)) from None
        except (RuntimeError,TimeoutError) as exc:
            message=str(exc)
            if "spending limit" in message or "Another session" in message or "Missing provider" in message:
                raise web.HTTPConflict(text=message) from None
            raise web.HTTPServiceUnavailable(text="Could not start the agent. Check local diagnostics.") from None
        return web.json_response(endpoint, headers={"Cache-Control":"no-store"})

    async def session(request):
        params=await json_body(request,["room","action"])
        room=params["room"]
        if not lab.active or room!=lab.active_info["session_id"]:
            raise web.HTTPGone(text="Session finished.")
        if params["action"]=="stop":
            events=await lab.stop(room)
        elif params["action"]=="poll":
            events=lab.active.events
        else:
            raise web.HTTPBadRequest(text="Unknown operation.")
        return web.json_response(visible(events),headers={"Cache-Control":"no-store"})

    async def data(_):
        path=RESULTS/"dashboard.json"
        return web.FileResponse(path) if path.is_file() else web.json_response([])

    site.app.router.add_get("/api/status",info)
    site.app.router.add_get("/api/report",data)
    site.app.router.add_post("/api/start",start)
    site.app.router.add_post("/api/session",session)
    if (RESULTS/"audio").exists():
        site.app.router.add_static("/audio/",RESULTS/"audio")


async def serve(port,paid):
    async with AsyncExitStack() as stack:
        lab=await stack.enter_async_context(Lab(paid=True)) if paid else None
        site=Site(port)
        configure(site,lab)
        await stack.enter_async_context(site)
        print(f"Half Second  {site.url}  {'Live provider calls enabled' if paid else 'Replay only'}",flush=True)
        await asyncio.Event().wait()


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--port",type=int,default=8787)
    cli.add_argument("--paid",action="store_true")
    opts=cli.parse_args()
    try:
        asyncio.run(serve(opts.port,opts.paid))
    except KeyboardInterrupt:
        pass
