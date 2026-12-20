"""Fixed model, tier, instructions and question across three Responses API paths.

No microphone or speech provider. The warmup has no access to the user's
forthcoming words. Charge both the warmup and the full logical continuation.
A response ID is ephemeral and must never be saved in the results.
"""

import argparse
import asyncio
import hashlib
import json
import random
import time
from contextlib import AsyncExitStack, aclosing
from itertools import permutations
from pathlib import Path

import aiohttp

from bench.calculator_screen import CASES as SUMS
from bench.flash_delivery import connections
from bench.paired import controller_lock
from bench.reply_policy import CASES, Trace
from bench.trial import durable, sha
from control.admission import RecordedMeter
from workers.answer import boundary, instructions
from workers.cloud import LEDGER
from workers.tiers import DEFAULT, charge, request_body
from workers.turn_policy import identity
from workers.voice_input import auth
from workers.voice_streams import Channel, ProviderFault

ENDPOINT = "api.openai.com/v1/responses"
ARMS = ("socket", "fork", "http")
ITEMS = CASES + SUMS
WARM = ("", "What is the opposite of sunrise?")


def schedule(seed):
    order = list(range(1, len(ITEMS) + 1))
    rng = random.Random(seed)
    rng.shuffle(order)
    sequence = list(permutations(ARMS))
    requests = []
    for ix, i in enumerate([0, *order]):
        if ix % len(sequence) == 1:
            rng.shuffle(sequence)
        notes, question = ITEMS[i - 1] if i else WARM
        for k, arm in enumerate(sequence[(ix - 1) % len(sequence)] if i else ARMS, 1):
            uid = hashlib.sha256(f"delivery|{seed}|{arm}|{i}".encode()).hexdigest()[:22]
            requests.append(
                dict(
                    uid=uid, index=i, position=k, arm=arm, notes=notes, question=question, warmup=i == 0
                )
            )
    return requests


def context(notes):
    return request_body(DEFAULT, [{"role": "system", "content": instructions(notes)}])


def preparation(notes):
    return dict(context(notes), generate=False)


def continuation(notes, question, parent=None):
    full = context(notes)
    last = dict(role="user", content=identity(question))
    full["input"].append(last)
    if parent is None:
        return full, full
    if not isinstance(parent, str) or not parent:
        raise ValueError("Missing response parent")
    body = dict(full, input=[last], previous_response_id=parent)
    return body, full


async def events(stream):
    """Decode SSE, including split data fields, comments and a trailing frame."""
    data = []
    count = 0
    async for raw in stream:
        line = raw.rstrip(b"\r\n")
        if not line:
            if data:
                message = b"\n".join(data)
                data = []
                count = 0
                if message == b"[DONE]":
                    return
                yield json.loads(message)
            continue
        if line.startswith(b"data:"):
            value = line[5:].removeprefix(b" ")
            count += len(value) + 1
            if count > 2**20:
                raise ProviderFault("Oversized event")
            data.append(value)
    if data and data != [b"[DONE]"]:
        yield json.loads(b"\n".join(data))


async def stream_http(client, body, meter, bill):
    permit = meter.admission.request("openai")
    certain = True
    try:
        headers = auth()
        receipt = bill()
        certain = False
        async with client.post(
            "https://" + ENDPOINT,
            headers=headers,
            json=dict(body, stream=True),
            allow_redirects=False,
        ) as response:
            if response.status != 200:
                raise ProviderFault(f"HTTP {response.status}")
            if response.content_type != "text/event-stream":
                raise ProviderFault("Unexpected response format")
            async for event in events(response.content):
                if certain:
                    raise ProviderFault("Extra event after terminal")
                if event.get("type") in {
                    "response.completed",
                    "response.failed",
                    "response.incomplete",
                    "response.cancelled",
                    "error",
                }:
                    certain = True
                    receipt(event)
                yield event
            if not certain:
                raise ProviderFault("No terminal event")
    finally:
        permit.finish(certain=certain)


def spend(meter):
    entry = meter.ledger().get("openai", {})
    return entry.get("posted", 0) + entry.get("unresolved", 0)


async def step(client, channel, stats, meter, body, logical, row, *, prefix=False, http=False):
    """Pass the complete logical input to cost accounting even on a fork."""

    def bill():
        return charge(meter, logical, lambda **kw: row.update(kw))

    earlier = spend(meter)
    reused = stats["reused"]
    connected = stats["connected"]
    socket = channel.ws
    stream = stream_http(client, body, meter, bill) if http else channel.request(body, before_send=bill)
    text = ""
    parent = None
    started = time.monotonic_ns()

    def stamp():
        return round((time.monotonic_ns() - started) / 1e6, 3)

    try:
        async with asyncio.timeout(12), aclosing(stream):
            async for event in stream:
                if event["type"] == "response.output_text.delta":
                    piece = event["delta"]
                    if prefix and piece:
                        raise ProviderFault("Warmup unexpectedly generated an answer")
                    if piece:
                        row.setdefault("first_ms", stamp())
                        text += piece
                        if boundary(text):
                            row.setdefault("sentence_ms", stamp())
                elif event["type"] == "response.completed":
                    row["complete_ms"] = stamp()
                    parent = event["response"].get("id")
        if row.get("status") != "response.completed":
            raise ProviderFault("Missing completion")
        if prefix:
            if not parent or text:
                raise ProviderFault("Unusable warmup")
        else:
            if not text.strip():
                raise ProviderFault("Missing text")
            # The worker publishes the remaining text on clean completion.
            row.setdefault("sentence_ms", row["complete_ms"])
            row["text"] = text
        return parent
    finally:
        row["wall_ms"] = stamp()
        row["reused"] = (
            (stats["reused"] > reused and stats["connected"] == connected)
            if http
            else (socket is channel.ws and socket is not None)
        )
        row["estimated_micros"] = spend(meter) - earlier


async def attempt(item, client, channel, stats, meter, out):
    result = dict(uid=item["uid"], warmup=item["warmup"], answer={})
    durable(out, dict(state="started", uid=item["uid"]))
    try:
        parent = None
        if item["arm"] == "fork":
            prefix = preparation(item["notes"])
            result["preparation"] = {}
            parent = await step(
                client, channel, stats, meter, prefix, prefix, result["preparation"], prefix=True
            )
        body, logical = continuation(item["notes"], item["question"], parent)
        await step(
            client, channel, stats, meter, body, logical, result["answer"], http=item["arm"] == "http"
        )
    except (ProviderFault, TimeoutError, OSError, ValueError, aiohttp.ClientError) as error:
        safe = str(error) if isinstance(error, ProviderFault) else type(error).__name__
        durable(out, dict(**result, state="failed", error=safe))
        print("failed", item["index"], item["arm"], safe)
        return False
    durable(out, dict(**result, state="completed"))
    return True


def resume_index(records, offers):
    index = 0
    last = None
    for r in records:
        if r["state"] == "started":
            if index >= len(offers) or r["uid"] != offers[index]["uid"]:
                raise ValueError("Offer order changed")
            last = r["uid"]
            index += 1
        elif r["state"] in {"completed", "failed"} and last and r["uid"] == last:
            last = None
        else:
            raise ValueError("Invalid result")
    return index


async def run(folder, seed, paid, resume):
    offers = schedule(seed)
    print(
        len(offers),
        "offers including warmups,",
        sum(x["arm"] == "fork" for x in offers),
        "additional context preparations",
    )
    if not paid:
        return
    tracked = [
        Path(__file__),
        Path("bench/flash_delivery.py"),
        Path("bench/reply_policy.py"),
        Path("bench/calculator_screen.py"),
        *(
            Path("workers") / (m + ".py")
            for m in ("tiers", "turn_policy", "voice_streams", "answer", "voice_input")
        ),
    ]
    plan = dict(offers=offers, seed=seed, profile=DEFAULT, sources={p.name: sha(p) for p in tracked})
    with controller_lock(LEDGER.parent):
        folder.mkdir(parents=True, exist_ok=resume)
        target = folder / "plan.json"
        log = folder / "offers.jsonl"
        if resume:
            if json.loads(target.read_text()) != plan:
                raise ValueError("Changed delivery plan")
            consumed = resume_index([json.loads(line) for line in log.read_text().splitlines()], offers)
            offers = offers[consumed:]
            if not offers:
                raise ValueError("All requests attempted")
        else:
            target.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n")
        stats = dict(reused=0, connected=0)
        async with AsyncExitStack() as stack:
            meter = RecordedMeter(LEDGER, Trace())
            stack.callback(meter.close)
            client = await stack.enter_async_context(
                aiohttp.ClientSession(trace_configs=[connections(stats)])
            )
            socket = await stack.enter_async_context(aiohttp.ClientSession())
            channel = Channel(socket, "openai", "wss://" + ENDPOINT, auth())
            channel.admission = meter.admission
            await stack.enter_async_context(channel)
            failed = 0
            with log.open("a") as out:
                for i, item in enumerate(offers, 1):
                    ok = await attempt(item, client, channel, stats, meter, out)
                    failed += int(not ok)
                    if not ok and (item["warmup"] or failed >= 3):
                        raise RuntimeError("Provider errors, all attempts retained")
                    if i % 12 == 0:
                        print(
                            i,
                            "attempts,",
                            failed,
                            "failed,",
                            spend(meter),
                            "reserved or posted micros",
                            flush=True,
                        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--seed", type=int, default=1918661)
    cli.add_argument("--paid", action="store_true")
    cli.add_argument("--resume", action="store_true")
    asyncio.run(run(**vars(cli.parse_args())))
