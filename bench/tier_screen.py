"""Paid, paired text replay through the voice worker's exact streaming interface."""

import argparse
import asyncio
import hashlib
import json
import os
import random
import re
import time
from pathlib import Path

import aiohttp

from control.budget import CloudMeter
from control.rooms import ROOT
from workers.cloud import LEDGER, POLICY, Channel, phrase_ready
from workers.tiers import PROFILES, charge, request_body


def cases():
    archive = ROOT / "results/cloud/calls"
    paths = [archive / f"public23/livekit-{i:02d}.json" for i in range(1, 32)]
    paths.append(archive / "parcel23sip/livekit.json")
    for p in paths:
        call = json.loads(p.read_text())
        prompt = POLICY
        if call["notes"]:
            prompt += "\nBackground for related questions only: " + call["notes"]
        history = [dict(role="system", content=prompt)]
        finals = [e["text"] for e in call["events"] if e["event"] == "final"]
        replies = [e["text"] for e in call["events"] if e["event"] == "answer"]
        for i, (turn, text, reply) in enumerate(zip(call["turns"], finals, replies, strict=True), 1):
            name = "parcel-" + str(i) if len(finals) > 1 else "public-" + p.stem[-2:]
            history.append(dict(role="user", content=text))
            yield name, turn["text"], history.copy()
            history.append(dict(role="assistant", content=reply))


def schedule(*, clean=False):
    rng = random.Random(6219)
    questions = list(cases())
    rng.shuffle(questions)
    order = list(PROFILES)
    for i, q in enumerate(questions):
        if i % len(order) == 0:
            rng.shuffle(order)
        if clean:
            name, reference, messages = q
            if words_only(reference) == words_only(messages[-1]["content"]):
                continue
            q = name, reference, [*messages[:-1], dict(role="user", content=reference)]
        for profile in order:
            yield profile, *q
        order = order[1:] + order[:1]


def words_only(text):
    return re.sub("[^a-z0-9]", "", text.casefold())


async def measure(channel, meter, profile, question, reference, messages):
    body = request_body(profile, messages)
    row = dict(
        profile=profile,
        question=question,
        reference=reference,
        heard=messages[-1]["content"],
        answer="",
        prompt_sha256=hashlib.sha256(json.dumps(messages).encode()).hexdigest(),
    )
    await channel.connect()
    receipt = charge(meter, body, row.update)
    start = time.perf_counter()
    try:
        async with asyncio.timeout(12):
            async for event in channel.request(body, receipt=receipt):
                ms = round(1000 * (time.perf_counter() - start), 2)
                if event["type"] == "response.output_text.delta":
                    row["answer"] += event["delta"]
                    if row["answer"].strip():
                        row.setdefault("token_ms", ms)
                    if phrase_ready(row["answer"], True):
                        row.setdefault("phrase_ms", ms)
                elif event["type"] == "response.completed":
                    row["done_ms"] = ms
                    if row["answer"].strip():
                        row.setdefault("phrase_ms", ms)
    except (TimeoutError, RuntimeError, aiohttp.ClientError, OSError) as exc:
        row["error"] = type(exc).__name__
    return row


async def run(target, *, clean=False):
    meter = CloudMeter(LEDGER)
    try:
        async with aiohttp.ClientSession() as session:
            stream = Channel(
                session,
                "openai",
                "wss://api.openai.com/v1/responses",
                {"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]},
            )
            try:
                with target.open("x") as out:
                    failures = 0
                    for index, args in enumerate(schedule(clean=clean), 1):
                        row = await measure(stream, meter, *args)
                        print(json.dumps(row, ensure_ascii=False), file=out, flush=True)
                        print(
                            index,
                            row["profile"],
                            row.get("tier"),
                            row.get("phrase_ms"),
                            row.get("status"),
                        )
                        failures = 0 if "done_ms" in row else failures + 1
                        if failures >= 3:
                            raise RuntimeError("Repeated provider failures")
            finally:
                await stream.close()
    finally:
        print(meter.total())
        meter.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument(
        "--clean", action="store_true", help="Replay only differences with corrected ASR text"
    )
    cli.add_argument("--paid", action="store_true", required=True)
    options = cli.parse_args()
    asyncio.run(run(options.output, clean=options.clean))
