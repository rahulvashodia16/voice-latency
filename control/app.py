"""Read-only review by default. Pick either on-device or paid microphone calls."""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from contextlib import AsyncExitStack

import numpy as np
from aiohttp import web

from bench.fixtures import FIXTURES
from bench.scoring import speech_regions
from control.pool import CloudPool, NoCapacity
from control.rooms import FAILURES, IDLE_SECONDS, ROOT, Lab
from control.site import Site
from workers import grammar
from workers.common import ADAPTIVE_STRATEGIES, LIVE_STRATEGIES, PREVIEW_ASR
from workers.vocabulary import VOCABULARY_STRATEGIES, read_vocabulary

RESULTS = ROOT / "results"


def findings():
    result = []
    for path in (
        RESULTS / "on-device/replay-dashboard.json",
        RESULTS / "on-device/tuned-dashboard.json",
        RESULTS / "on-device/requests-dashboard.json",
        RESULTS / "on-device/direct-dashboard.json",
        RESULTS / "on-device/dashboard.json",
        RESULTS / "dashboard.json",
    ):
        if path.is_file():
            data = json.loads(path.read_text())
            result.extend(data if isinstance(data, list) else [data])
    return result


def rehearsals():
    calls = []
    for path in (RESULTS / "on-device/calls.json", RESULTS / "live-demo/calls.json"):
        if path.is_file():
            calls.extend(json.loads(path.read_text()))
    return calls


def visible(events):
    # The office-hours experiment sends a normalized question to the LLM. Show what was heard.
    raw = any(e["event"] == "raw_final" for e in events)
    public = []
    for e in events:
        if raw and e["event"] == "final":
            continue
        if e["event"] in {
            "state",
            "interim",
            "final",
            "raw_final",
            "answer",
            "error",
            "provider_error",
            "generated",
        }:
            item = {k: e[k] for k in ("event", "text", "state", "kind") if k in e}
            if e["event"] == "answer" and e.get("interrupted"):
                # The SDK may report text generated beyond the last audible word.
                item["text"] = "Interrupted by caller"
            if item["event"] == "raw_final":
                item["event"] = "final"
            public.append(item)
    return public


def configure(site, lab=None):
    on_device = bool(getattr(lab, "local", False))
    cloud = bool(getattr(lab, "cloud", False))
    site.serve_fixtures = not (on_device or cloud)
    index = {}
    if site.serve_fixtures:
        index = json.loads((FIXTURES / "index.json").read_text())
        index.update(json.loads((FIXTURES / "extra.json").read_text()))

    async def info(_):
        return web.json_response(
            dict(
                paid=bool(lab and lab.paid),
                cloud=cloud,
                strategy=getattr(lab, "cloud_strategy", None) if cloud else None,
                preview_asr=getattr(lab, "preview_asr", None) if cloud else None,
                pcm=bool(cloud and lab.pcm),
                local=on_device,
                reference_mode=on_device and getattr(lab, "reference", False),
                local_model=getattr(lab, "local_model", "") if on_device else "",
                training_choice=bool(on_device and getattr(lab,"has_training_choice",False)),
                grammar=on_device and grammar.available(),
                rehearsals=[] if cloud else rehearsals(),
                clips={
                    k: dict(text=v["text"], end=v["end"], history=v["history"])
                    for k, v in index.items()
                    if k != "interrupt"
                },
            )
        )

    async def json_body(request, keys, *, allow_notes=False):
        if not lab or not (lab.paid or on_device):
            raise web.HTTPForbidden(text="Live sessions are disabled.")
        size = request.content_length
        if (
            request.content_type != "application/json"
            or request.headers.get("Content-Encoding")
            or not size
            or size > (4096 if allow_notes else 1024)
        ):
            raise web.HTTPBadRequest(text="Invalid session settings.")
        try:
            params = await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text="Invalid JSON.") from None
        if (
            not isinstance(params, dict)
            or set(params) - ({"notes","training"} if allow_notes and on_device else {"notes"} if allow_notes else set()) != set(keys)
            or not all(isinstance(v, str) for v in params.values())
        ):
            raise web.HTTPBadRequest(text="Invalid session settings.")
        return params

    def owner(room):
        return lab.for_room(room) if isinstance(lab, CloudPool) else lab

    async def start(request):
        params = await json_body(request, ["worker", "condition", "eagerness", "clip"], allow_notes=True)
        clip = params.pop("clip")
        if (clip == "mic") != (params["condition"] == "live"):
            raise web.HTTPBadRequest(text="Use live mode for microphone calls. Reload the page.")
        if on_device and (clip != "mic" or params["worker"] not in {"livekit", "pipecat"}):
            raise web.HTTPBadRequest(text="Choose LiveKit or Pipecat for on-device voice.")
        if cloud and (clip != "mic" or params["worker"] not in {"livekit", "pipecat"}):
            raise web.HTTPBadRequest(text="Choose LiveKit or Pipecat for cloud voice.")
        if "training" in params and (params["training"]!="conversation" or not getattr(lab,"has_training_choice",False)):
            raise web.HTTPBadRequest(text="Unsupported training option")
        notes = params.pop("notes", "")
        invalid = any(c == "\x00" or "\ud800" <= c <= "\udfff" for c in notes)
        if len(notes) > 600 or invalid or (notes and clip != "mic"):
            raise web.HTTPBadRequest(
                text="Call notes must be 600 characters or fewer and only used live."
            )
        if clip != "mic" and (clip not in index or clip == "interrupt"):
            raise web.HTTPBadRequest(text="Unknown clip.")
        try:
            endpoint = await lab.start(
                **params, history=index[clip]["history"] if clip != "mic" else "", notes=notes.strip()
            )
        except ValueError as exc:
            raise web.HTTPBadRequest(text=str(exc)) from None
        except NoCapacity as exc:
            raise web.HTTPTooManyRequests(text=str(exc), headers={"Retry-After": "2"}) from None
        except (RuntimeError, TimeoutError) as exc:
            message = str(exc)
            if (
                "spending limit" in message
                or "speech credits remaining" in message
                or "Another session" in message
                or "Missing provider" in message
                or message in FAILURES.values()
            ):
                raise web.HTTPConflict(text=message) from None
            raise web.HTTPServiceUnavailable(
                text="Could not start the agent. Check local diagnostics."
            ) from None
        slot = owner(endpoint["room"])
        if slot and slot.active and slot.active_info["session_id"] == endpoint["room"]:
            slot.active_info["clip"] = clip
        return web.json_response(endpoint, headers={"Cache-Control": "no-store"})

    async def pause(request):
        params = await json_body(request, ["room", "level"])
        slot = owner(params["room"])
        if not slot:
            raise web.HTTPGone(text="Call is no longer active.")
        try:
            result = await slot.change_pause(**params)
        except ValueError as exc:
            raise web.HTTPBadRequest(text=str(exc)) from None
        except LookupError as exc:
            raise web.HTTPGone(text=str(exc)) from None
        except (TimeoutError, ConnectionError):
            raise web.HTTPServiceUnavailable(text="The agent did not confirm the setting.") from None
        return web.json_response(result, headers={"Cache-Control": "no-store"})

    async def onset(request):
        if not lab or cloud or not lab.paid or not lab.active:
            raise web.HTTPForbidden()
        current = lab.active_info
        if current.get("clip") not in index or current["session_id"] != request.headers.get(
            "X-Session-Id"
        ):
            raise web.HTTPForbidden()
        size = request.content_length or 0
        if (
            request.content_type != "application/octet-stream"
            or request.headers.get("Content-Encoding")
            or not 0 < size <= 35 * 48000 * 2
            or size % 2
        ):
            raise web.HTTPBadRequest()
        data = await request.read()
        if len(data) != size:
            raise web.HTTPBadRequest()
        regions = speech_regions(np.frombuffer(data, dtype="<i2"), 48000)
        return web.json_response(regions[0][0] if regions else None)

    async def session(request):
        params = await json_body(request, ["room", "action"])
        room = params["room"]
        slot = owner(room)
        info = slot.active_info if slot else {}
        if room != info.get("session_id"):
            raise web.HTTPGone(text="Session finished.")
        if not slot.active or "reason" in info:
            raise web.HTTPGone(text=info.get("reason", "Session finished."))
        if params["action"] == "stop":
            events = await slot.stop(room)
        elif params["action"] == "poll":
            info["heartbeat"] = time.monotonic()
            events = slot.active.events
        else:
            raise web.HTTPBadRequest(text="Unknown operation.")
        public = visible(events)
        if info.get("clip") == "mic":
            # Return confirmed turns and only the current partial, never a private draft.
            public = [
                e
                for e in public
                if e["event"] in {"answer", "final"}
                or (e is public[-1] and e["event"] in {"interim", "state"})
            ]
            now = time.monotonic()
            left = IDLE_SECONDS - (now - info.get("activity", now))
            if not info.get("speaking") and left <= 20:
                public.append(
                    dict(event="idle", text=f"Speak to keep the call open. {max(0, int(left))}s left.")
                )
            elif now - info.get("waiting", now) > 10:
                public.append(
                    dict(
                        event="slow",
                        text="No reply yet. Try again or restart the local call."
                        if on_device
                        else "No reply yet. Try asking again or reconnect and check provider credits.",
                    )
                )
            elif now - info.get("waiting", now) > 3:
                public.append(
                    dict(event="slow", text="Still waiting for the voice service. You can keep talking.")
                )
        return web.json_response(public, headers={"Cache-Control": "no-store"})

    async def data(_):
        return web.json_response([] if cloud else findings())

    site.app.router.add_get("/api/status", info)
    site.app.router.add_get("/api/report", data)
    site.app.router.add_post("/api/start", start)
    site.app.router.add_post("/api/session", session)
    site.app.router.add_post("/api/onset", onset)
    if on_device or cloud:
        site.app.router.add_post("/api/pause", pause)
    for folder in (() if cloud else ("audio", "live-demo", "on-device")):
        if (RESULTS / folder).is_dir():
            site.app.router.add_static(f"/{folder}/", RESULTS / folder)


async def serve(port, paid, local=False, large=False, cloud=False, *, capacity=1, strategy="overlap",
                isolated_input=False, preview_asr=None, vocabulary=None, resolve_disputes=False,
                spoken_controls=False, join_previews=False, clarify_ambiguity=False,
                guard_last_word=False, recover_speech=False, clarify_missed=False,
                direct_values=False, complete_voice=False, verify_missed=False, reference_mode=False):
    if direct_values and (not cloud or strategy not in VOCABULARY_STRATEGIES):
        raise ValueError("Direct values require a primary adaptive Flux stream")
    if complete_voice and (not cloud or strategy not in {"adaptive", "assisted"}):
        raise ValueError("Complete phrase delivery requires adaptive or assisted Flash speech")
    if verify_missed and not clarify_missed:
        raise ValueError("Source checks require missed speech clarification")
    if clarify_missed and (not cloud or strategy not in {"adaptive", "assisted"}):
        raise ValueError("Clarifying missed audio requires adaptive or assisted Flash speech")
    if recover_speech and (not cloud or strategy not in {"adaptive", "assisted"}):
        raise ValueError("Voice recovery requires adaptive or assisted Flash speech")
    if guard_last_word and (not cloud or strategy not in VOCABULARY_STRATEGIES):
        raise ValueError("The last-word guard requires an adaptive Flux stream")
    if clarify_ambiguity and (not cloud or strategy not in ADAPTIVE_STRATEGIES):
        raise ValueError("Clarification policy requires an adaptive cloud call")
    if join_previews and (not cloud or strategy not in {"assisted", "local-voice"}):
        raise ValueError("Joining previews requires assisted or local-voice")
    if spoken_controls and (not cloud or strategy not in VOCABULARY_STRATEGIES):
        raise ValueError("Spoken controls require a primary adaptive Flux stream")
    if resolve_disputes and (not cloud or strategy not in VOCABULARY_STRATEGIES):
        raise ValueError("Dispute resolution requires a primary adaptive Flux stream")
    if vocabulary is not None and not cloud:
        raise ValueError("Vocabulary requires a cloud call")
    async with AsyncExitStack() as stack:
        lab = None
        if cloud:
            lab = await stack.enter_async_context(
                CloudPool(capacity, strategy=strategy, isolated_input=isolated_input,
                          preview_asr=preview_asr, vocabulary=vocabulary)
            )
            for slot in lab.slots:
                if direct_values:
                    slot.experiment["direct_values"] = True
                if complete_voice:
                    slot.experiment["complete_voice"] = True
            if clarify_missed:
                for slot in lab.slots:
                    slot.experiment["clarify_missed"] = True
                    if verify_missed:
                        slot.experiment["verify_missed"] = True
            if recover_speech:
                for slot in lab.slots:
                    slot.experiment["recover_speech"] = True
            if guard_last_word:
                for slot in lab.slots:
                    slot.experiment["guard_last_word"] = True
            if clarify_ambiguity:
                for slot in lab.slots:
                    slot.experiment["clarify_ambiguity"] = True
            if join_previews:
                for slot in lab.slots:
                    slot.experiment["join_previews"] = True
            if spoken_controls:
                for slot in lab.slots:
                    slot.experiment["spoken_controls"] = True
            if resolve_disputes:
                for slot in lab.slots:
                    slot.experiment["resolve_disputes"] = True
        elif paid or local:
            lab = await stack.enter_async_context(
                Lab(paid=paid, interactive=True, local=local, large=large, isolated_input=isolated_input)
            )
            lab.reference = reference_mode
        site = Site(port)
        configure(site, lab)
        await stack.enter_async_context(site)
        print(
            f"Half Second  {site.url}  {'On-device' if local else 'Live provider calls enabled' if paid else 'Replay only'}",
            flush=True,
        )
        await asyncio.Event().wait()


def main(argv=None):
    cli = argparse.ArgumentParser()
    cli.add_argument("--port", type=int, default=8787)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--paid", action="store_true")
    mode.add_argument("--cloud", action="store_true", help="Metered Deepgram, OpenAI and ElevenLabs calls")
    mode.add_argument("--local", action="store_true")
    cli.add_argument("--reference-mode", action="store_true", help="Use caller notes as a reference for local calls")
    cli.add_argument("--large", action="store_true", help="Use the optional 4B model with --local")
    cli.add_argument("--capacity", type=int, default=1, help="Maximum simultaneous cloud calls")
    cli.add_argument("--strategy", default="overlap", choices=LIVE_STRATEGIES,
                     help="Select a cloud strategy. assisted uses a local preview, local-voice also synthesizes here, hybrid and hybrid-v2 use local recognition and speech with OpenAI text, openai is a single-provider control.")
    cli.add_argument("--isolated-input", action="store_true",
                     help="Disable LiveKit echo warmup only for an echo-free feed or isolated headset")
    cli.add_argument("--preview-asr", choices=PREVIEW_ASR, help="Choose the private local recognizer for assisted and local-voice")
    cli.add_argument("--direct-values", action="store_true",
                     help="Allow a short answer with units for a single, unambiguous value")
    cli.add_argument("--complete-voice", action="store_true",
                     help="Hold each Flash answer phrase until synthesis completes")
    cli.add_argument("--verify-missed", action="store_true",
                     help="Check sources with Sol Fast after a loss, requires --clarify-missed")
    cli.add_argument("--clarify-missed", action="store_true",
                     help="Ask to repeat only after unrecognized continued speech")
    cli.add_argument("--recover-speech", action="store_true",
                     help="Allow one separately metered standby request on a stalled opening")
    cli.add_argument("--guard-last-word", action="store_true",
                     help="Wait for stronger recognition evidence on uncertain manual ends")
    cli.add_argument("--clarify-ambiguity", action="store_true",
                     help="Ask only when plausible readings change the answer")
    cli.add_argument("--join-previews", action="store_true",
                     help="Test private text from overlapping primary and local transcripts")
    cli.add_argument("--spoken-controls", action="store_true",
                     help="Listen for short spoken pause commands during output using the optional local keyword model")
    cli.add_argument("--resolve-disputes", action="store_true",
                     help="Use Sol Fast for one confirmed word disagreement or homophone pair in the notes")
    cli.add_argument("--vocabulary-file", metavar="FILE",
                     help="Send a fixed UTF-8 catalog, one term per line, to primary Deepgram STT "
                          "for all calls. Requires --cloud and assisted, adaptive or local-voice. "
                          "Keyterm fees may apply.")
    opts = cli.parse_args(argv)
    if opts.reference_mode and not opts.local:
        cli.error("--reference-mode requires --local")
    if opts.direct_values and (not opts.cloud or opts.strategy not in VOCABULARY_STRATEGIES):
        cli.error("--direct-values requires --cloud and assisted, adaptive or local-voice")
    if opts.complete_voice and (not opts.cloud or opts.strategy not in {"adaptive", "assisted"}):
        cli.error("--complete-voice requires --cloud and assisted or adaptive")
    if opts.verify_missed and not opts.clarify_missed:
        cli.error("--verify-missed requires --clarify-missed")
    if opts.clarify_missed and (not opts.cloud or opts.strategy not in {"adaptive", "assisted"}):
        cli.error("--clarify-missed requires --cloud and assisted or adaptive")
    if opts.recover_speech and (not opts.cloud or opts.strategy not in {"adaptive", "assisted"}):
        cli.error("--recover-speech requires --cloud and assisted or adaptive")
    if opts.guard_last_word and (not opts.cloud or opts.strategy not in VOCABULARY_STRATEGIES):
        cli.error("--guard-last-word requires --cloud and assisted, adaptive or local-voice")
    if opts.clarify_ambiguity and (not opts.cloud or opts.strategy not in ADAPTIVE_STRATEGIES):
        cli.error("--clarify-ambiguity requires --cloud with an adaptive strategy")
    if opts.join_previews and (not opts.cloud or opts.strategy not in {"assisted", "local-voice"}):
        cli.error("--join-previews requires --cloud and assisted or local-voice")
    if opts.spoken_controls and (not opts.cloud or opts.strategy not in VOCABULARY_STRATEGIES):
        cli.error("--spoken-controls requires --cloud and assisted, adaptive or local-voice")
    if opts.resolve_disputes and (not opts.cloud or opts.strategy not in VOCABULARY_STRATEGIES):
        cli.error("--resolve-disputes requires --cloud and assisted, adaptive or local-voice")
    if opts.preview_asr and opts.strategy not in {"assisted", "local-voice"}:
        cli.error("--preview-asr requires --strategy assisted or local-voice")
    if opts.isolated_input and not (opts.cloud or opts.local):
        cli.error("--isolated-input requires --cloud or --local")
    if opts.strategy != "overlap" and not opts.cloud:
        cli.error("--strategy requires --cloud")
    if opts.capacity < 1 or (opts.capacity != 1 and not opts.cloud):
        cli.error("--capacity requires --cloud and a positive integer")
    if opts.large and not opts.local:
        cli.error("--large requires --local")
    vocabulary = None
    if opts.vocabulary_file is not None:
        if not opts.cloud or opts.strategy not in VOCABULARY_STRATEGIES:
            cli.error("--vocabulary-file requires --cloud and --strategy assisted, adaptive or local-voice")
        try:
            vocabulary = read_vocabulary(opts.vocabulary_file)
        except ValueError as exc:
            cli.error(str(exc))
    try:
        asyncio.run(serve(opts.port, opts.paid or opts.cloud, opts.local, opts.large, opts.cloud, capacity=opts.capacity, strategy=opts.strategy,
                          isolated_input=opts.isolated_input, preview_asr=opts.preview_asr,
                          vocabulary=vocabulary, resolve_disputes=opts.resolve_disputes,
                          spoken_controls=opts.spoken_controls, join_previews=opts.join_previews,
                          clarify_ambiguity=opts.clarify_ambiguity, guard_last_word=opts.guard_last_word,
                          recover_speech=opts.recover_speech, clarify_missed=opts.clarify_missed,
                          verify_missed=opts.verify_missed, reference_mode=opts.reference_mode,
                          direct_values=opts.direct_values, complete_voice=opts.complete_voice))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
