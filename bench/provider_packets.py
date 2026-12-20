"""Neutral protocol probes. No caller, reference answer or latency qualification.

Inspect which completion signals can be checked using a normal opening and
final. Only fictional text, timing, packet lengths and sanitized metadata are
retained. Never save headers, authentication, request IDs or raw wire frames.
"""

import argparse
import asyncio
import base64
import hashlib
import json
import os
import time
from contextlib import AsyncExitStack, aclosing, closing
from importlib import import_module
from pathlib import Path
from unittest.mock import patch

import aiohttp
import numpy as np
import soundfile as sf

from bench.duplex_smoke import Quiet, write
from bench.paired import controller_lock
from bench.trial import durable, sha
from control.admission import RecordedMeter
from workers.adaptive import Adaptive
from workers.cloud import LEDGER
from workers.tiers import DEFAULT, PROFILES
from workers.voice_output import Flash

QUESTIONS = (
    "Which month follows May?",
    "What are the first three multiples of five, and which one is even?",
    "I said green, then changed it to blue. Which colour did I choose in the end?",
)
PHRASES = (
    "Use the main staircase.",
    "The total is $14.05.",
    "Turn left after the second bridge, follow the canal until the footpath ends, "
    "then take the first turning on the right and look for a wooden gate beside the garden.",
)
TEXT_FIELDS = ("type", "text", "delta", "content_index", "output_index", "sequence_number")
SPEECH_FIELDS = ("isFinal", "is_final", "alignment", "normalizedAlignment", "normalized_alignment")


class Trace(Quiet):
    turn = attempt = 0
    ended = False


def select(data, fields):
    return {k: data[k] for k in fields if k in data}


def opaque(value):
    if not isinstance(value, str):
        return None
    return hashlib.sha256(value.encode()).hexdigest()[:16]


def content(part):
    return (
        select(part, ("type", "text")) if part.get("type") == "output_text" else select(part, ("type",))
    )


def output(item):
    part = select(item, ("type", "role", "status", "phase"))
    if "id" in item:
        part["id"] = opaque(item["id"])
    if item.get("type") == "message" and "content" in item:
        part["content"] = [content(c) for c in item["content"]]
    return part


def metadata(event):
    """Keep only user-facing output, never reasoning data, payloads or IDs."""
    kind = event["type"]
    fields = (
        TEXT_FIELDS
        if kind.startswith("response.output_text.")
        else ("type", "sequence_number", "content_index", "output_index")
    )
    result = select(event, fields)
    for key in ("item_id", "response_id"):
        if key in event:
            result[key] = opaque(event[key])
    if kind.startswith("response.output_item."):
        result["item"] = output(event["item"])
    if kind.startswith("response.content_part."):
        result["part"] = content(event["part"])
    if kind in {"response.completed", "response.incomplete", "response.created", "response.in_progress"}:
        info = event["response"]
        summary = select(info, ("model", "status", "service_tier", "output_text"))
        if "id" in info:
            summary["id"] = opaque(info["id"])
        if "output" in info:
            summary["output"] = [output(item) for item in info["output"]]
        result["response"] = summary
    return result


def alignment(value):
    if not isinstance(value, dict):
        return None
    # Support both documented field spellings. Exclude unknowns.
    return select(
        value,
        (
            "chars",
            "charStartTimesMs",
            "charDurationsMs",
            "char_start_times_ms",
            "char_durations_ms",
            "characters",
            "character_start_times_seconds",
            "character_end_times_seconds",
        ),
    )


def speech_packet(event):
    raw = event.get("audio") or ""
    pcm = base64.b64decode(raw, validate=True)
    if len(pcm) % 2:
        raise ValueError("Incomplete PCM sample")
    result = {
        k: (v if k in ("isFinal", "is_final") else alignment(v))
        for k, v in select(event, SPEECH_FIELDS).items()
    }
    result.update(samples=len(pcm) // 2, pcm_sha256=hashlib.sha256(pcm).hexdigest())
    return result


def elapsed(start):
    return round((time.monotonic_ns() - start) / 1e6, 3)


async def probe_text(agent, question, packet_log=None):
    if packet_log is None:
        packet_log = []
    request = agent.llm.request

    async def observed(*args, **options):
        async with aclosing(request(*args, **options)) as stream:
            async for event in stream:
                packet_log.append(dict(at=elapsed(start), **metadata(event)))
                yield event

    start = time.monotonic_ns()
    with patch.object(agent.llm, "request", observed):
        async with asyncio.timeout(10):
            words = "".join([d async for d in agent.tokens([], question)])
    return dict(events=packet_log, output=words)


async def probe_voice(flash, phrase, destination, packet_log=None):
    if packet_log is None:
        packet_log = []
    blocks = []
    request = flash.channel.request

    async def observed(*args, **options):
        async with aclosing(request(*args, **options)) as stream:
            async for event in stream:
                packet_log.append(dict(at=elapsed(start), **speech_packet(event)))
                yield event

    start = time.monotonic_ns()
    with patch.object(flash.channel, "request", observed):
        async with asyncio.timeout(10):
            async for block in flash.chunks(phrase):
                blocks.append(block)
    data = np.frombuffer(b"".join(blocks), dtype="<i2")
    if not len(data) or len(data) != sum(p["samples"] for p in packet_log):
        raise ValueError("No complete audio")
    sf.write(destination, data, 24000, subtype="PCM_16")
    return dict(
        events=packet_log, samples=len(data), recording=destination.name, sha256=sha(destination)
    )


def schedule():
    jobs = []
    for i in range(len(QUESTIONS)):
        jobs.append(dict(action="response", text=QUESTIONS[i], profile=DEFAULT))
        for mode in ["regular", "sync"] if i % 2 == 0 else ["sync", "regular"]:
            jobs.append(dict(action=mode, text=PHRASES[i]))
    jobs.extend(dict(action="response", text=QUESTIONS[0], profile=p) for p in PROFILES if p != DEFAULT)
    return jobs


def sources():
    """Use paths of the modules actually loaded, even in an isolated staged test."""
    pins = {"bench/provider_packets.py": sha(Path(__file__))}
    for name in (
        "workers.adaptive", "workers.voice_streams", "workers.voice_output",
        "workers.response_text", "workers.tiers", "control.budget", "control.admission",
    ):
        pins[name.replace(".", "/") + ".py"] = sha(Path(import_module(name).__file__))
    return pins


async def run(root, paid):
    jobs = schedule()
    units = sum(len(row["text"]) + 2 for row in jobs if row["action"] != "response")
    print("Diagnostics", len(jobs), "Flash reservation (micros)", units * 180, flush=True)
    if not paid:
        return
    with controller_lock(LEDGER.parent):
        root.mkdir(mode=0o700, parents=True, exist_ok=False)
        trace = Trace()
        with closing(RecordedMeter(LEDGER, trace)) as meter:
            before = meter.total()
            write(
                root / "plan.json",
                dict(
                    schedule=jobs,
                    before=before,
                    units=units,
                    source=sources(),
                ),
            )
            try:
                async with aiohttp.ClientSession() as session, AsyncExitStack() as stack:
                    agent = Adaptive(
                        session, trace, dict(cloud_strategy="assisted", eagerness="high"), meter
                    )
                    speech = {"regular": agent.speech, "sync": Flash(session, trace, meter)}
                    speech["sync"].channel.params["sync_alignment"] = "true"
                    speech["sync"].channel.admission = meter.admission
                    await stack.enter_async_context(agent.llm)
                    for voice in speech.values():
                        stack.push_async_callback(voice.close)
                        await voice.start()
                    with (root / "events.jsonl").open("x") as log:
                        for n, row in enumerate(jobs):
                            action, text = row["action"], row["text"]
                            durable(log, dict(n=n, state="start"))
                            events = []
                            try:
                                if action == "response":
                                    agent.profile = row["profile"]
                                    agent.model, agent.tier = PROFILES[agent.profile]
                                    record = await probe_text(agent, text, events)
                                else:
                                    record = await probe_voice(speech[action], text, root / f"{n}.flac", events)
                            except Exception as error:
                                durable(log, dict(n=n, state="failed", events=events, cause=type(error).__name__))
                                raise
                            durable(log, dict(n=n, state="received", **record))
                            print(n, action, len(record["events"]), flush=True)
            finally:
                ledger = meter.ledger()
                write(root / "cost.json", dict(ledger=ledger, after=meter.total()))
                print(json.dumps(ledger), flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--paid", action="store_true")
    asyncio.run(run(**vars(parser.parse_args())))
