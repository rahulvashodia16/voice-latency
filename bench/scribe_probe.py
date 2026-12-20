"""Test the return-audit contract on the first neutral Flash packet probe, never caller audio."""

import argparse
import asyncio
import json
from contextlib import closing
from pathlib import Path

import aiohttp
import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from bench import packet_review, provider_packets, scribe_audit
from bench.paired import controller_lock
from bench.trial import sha
from control.budget import CloudMeter
from workers.cloud import LEDGER


def prepare(provider, dest):
    events = (provider / "events.jsonl").read_text().splitlines()
    row = provider_packets.schedule()[1]
    record = json.loads(events[3])
    if row["action"] != "regular" or record["state"] != "received" or record["n"] != 1:
        raise ValueError("Expected the first neutral synthesis")
    packet_review.read_voice(provider, row, record)
    raw, sr = sf.read(provider / "1.flac", dtype="float64")
    if sr != 24000 or raw.ndim != 1 or not 0 < len(raw) <= 240000:
        raise ValueError("Expected a short mono test phrase")
    pcm = np.clip(np.rint(resample_poly(raw, 2, 1) * 32768), -32768, 32767).astype("<i2")
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = dest / "neutral.flac"
    if not path.exists():
        sf.write(path, pcm, 48000, subtype="PCM_16")
    material, rate = sf.read(path, dtype="int16")
    if rate != 48000 or not np.array_equal(material, pcm):
        raise ValueError("Wrong neutral clip")
    return path, pcm


async def run(provider, dest, paid):
    with controller_lock(LEDGER.parent):
        path, data = prepare(provider, dest)
        meta = scribe_audit.stamp(path, data, 48000)
        if paid:
            with closing(CloudMeter(LEDGER)) as meter:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=45)) as client:
                    await scribe_audit.transcribe(client, meter, path, data, 48000)
        status = scribe_audit.verify(path, meta)
        print(status, meta["micros"], sha(path))
        if status == "saved":
            proof = json.loads(path.with_suffix(".audit.json").read_bytes())
            if not proof["words"]:
                raise ValueError("No words on a neutral turn")
            print("words", len(proof["words"]))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("provider", type=Path)
    cli.add_argument("dest", type=Path)
    cli.add_argument("--paid", action="store_true")
    asyncio.run(run(**vars(cli.parse_args())))
