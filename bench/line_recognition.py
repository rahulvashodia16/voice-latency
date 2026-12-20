"""Paced comparison using identical, isolated speech on fresh Flux streams.

One set of utterances, no keyterms, no notes, no shared history or prior.
This is a decoder screen with simulated PCMU, not a phone transport benchmark.
The endpoint timing check uses the source boundary only after recording.
"""

import argparse
import asyncio
import hashlib
import json
import random
from pathlib import Path

import aiohttp
import numpy as np
import soundfile as sf

from bench.context_probe import connection, packet, play
from bench.decoder_screen import variant
from bench.trial import durable, sha
from control.budget import CloudMeter
from workers.cloud import LEDGER
from workers.recognize import dither

MODES = (("wide", "in"), ("phone", "in"), ("dither", "in"), ("phone", "global"))


def waveforms(root):
    rows = json.loads((root / "input.json").read_text())["turns"]
    for row in rows:
        f = root / row["file"]
        if f.resolve().parent != root.resolve() or sha(f) != row["sha256"]:
            raise ValueError("Changed audio")
        x, sr = sf.read(f, dtype="float32")
        if sr != 16000 or x.ndim != 1 or len(x) > 15 * sr or np.max(abs(x)) < 0.001:
            raise ValueError("Unexpected input")
        original = variant(x, False)
        phone = variant(x, True)
        y = np.frombuffer(phone, dtype="<i2").astype(np.float32) / 32768
        yield row["sha256"], dict(wide=original, phone=phone, dither=variant(dither(y), False))


def schedule(inputs, seed, modes=MODES):
    rng = random.Random(seed)
    keys = sorted(inputs)
    rng.shuffle(keys)
    for uid in keys:
        for kind, region in rng.sample(modes, len(modes)):
            data = inputs[uid][kind]
            yield dict(uid=uid, kind=kind, region=region, pcm=hashlib.sha256(data).hexdigest())


async def try_one(client, meter, item, pcm):
    record = dict(item, connections=[], events=[])
    payload = packet(pcm)
    try:
        async with asyncio.timeout(25):
            async with connection(client, meter, item["region"], record, len(payload) / 32000) as ws:
                await play(ws, record, "isolated", payload)
    except Exception as e:
        record["failure"] = type(e).__name__
    return record


async def run(root, out, paid=False, seed=86122, regional_only=False):
    items = list(waveforms(root))
    inputs = dict(items)
    if not 1 <= len(inputs) == len(items) <= 128:
        raise ValueError("Expected distinct recordings")
    modes = MODES[:2] if regional_only else MODES
    order = list(schedule(inputs, seed, modes))
    plan = dict(
        seed=seed,
        regional_only=regional_only,
        order=order,
        driver=sha(Path(__file__)),
        stream=sha(Path(__file__).with_name("context_probe.py")),
        manifest=sha(root / "input.json"),
    )
    print(len(order), "metered recognition attempts")
    if not paid:
        return
    out.mkdir(parents=True)
    (out / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    meter = CloudMeter(LEDGER)
    try:
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as client:
            with (out / "records.jsonl").open("x") as log:
                for i in range(0, len(order), len(modes)):
                    batch = order[i : i + len(modes)]
                    for r in batch:
                        durable(log, dict(state="started", **r))
                    rows = await asyncio.gather(
                        *(try_one(client, meter, r, inputs[r["uid"]][r["kind"]]) for r in batch)
                    )
                    for row in rows:
                        durable(log, dict(state="terminal", **row))
                    print(i + len(rows), "of", len(order), flush=True)
                    if any("failure" in r for r in rows):
                        raise RuntimeError("Stopped on failed recognition, inspect records")
    finally:
        meter.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--paid", action="store_true")
    p.add_argument("--seed", type=int, default=86122)
    p.add_argument("--regional-only", action="store_true", help="Pair regional linear and PCMU only")
    asyncio.run(run(**vars(p.parse_args())))
