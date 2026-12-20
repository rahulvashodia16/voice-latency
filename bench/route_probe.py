"""Echo caller speech over real local PCMU and the seeded links without AI services."""

import argparse
import asyncio
import json
import os
import secrets
import traceback
from pathlib import Path

import numpy as np
import soundfile as sf

from bench.codec_probe import echo_delay
from bench.device import read_inputs
from bench.network import PROFILES
from bench.peer import Peer
from bench.sip import Bridge, database
from bench.trial import sha
from control.rooms import Lab


async def capture(bridge, profile, seed, out, audio):
    bridge.impairment, bridge.seed = profile, seed
    room = "echo-" + secrets.token_hex(6)
    info = dict(room=room, url=bridge.lab.url, token=bridge.lab.token(room, "observer"))
    pcm = np.zeros((len(audio) + 6 * 8000, 2), dtype="<i2")
    pcm[16000 : 16000 + len(audio), 0] = np.rint(audio * 32767)

    async def reflect():
        async with Peer(info) as peer:
            async for packet in peer.stream:
                await peer.put(bytes(packet.frame.data))

    reflector = asyncio.create_task(reflect())

    def complete(now, last):
        if reflector.done():
            reflector.result()
            raise RuntimeError("Echo peer stopped")
        return now >= len(audio) + 4 * 8000

    try:
        async with bridge.connect(info) as call:
            stereo = await call.stream(pcm, complete)
    finally:
        reflector.cancel()
        await asyncio.gather(reflector, return_exceptions=True)
    stats = call.stats
    if not stats["auth"] or not stats["bye_ok"] or stats["codec"] != "PCMU":
        raise RuntimeError("Incomplete phone route")
    for key in ("up", "down"):
        counter = stats["simulation"][key]
        if counter["offered"] != sum(counter[k] for k in ("dropped", "cancelled", "delivered")):
            raise RuntimeError("Unaccounted packets")
    path = out / (profile + ".flac")
    sf.write(path, stereo, 8000, subtype="PCM_16")
    result = dict(status="measured", audio_sha256=sha(path), network=stats)
    try:
        result.update(echo_delay(stereo, 16000, len(audio)))
    except ValueError:
        result.update(status="unaligned")
    return result


async def run(args):
    args.out.mkdir(parents=True, exist_ok=False)
    _, clips = read_inputs(args.input, 8000)
    audio = clips[args.index - 1]
    async with (
        database() as redis,
        Lab(redis=redis) as lab,
        Bridge(lab, short_buffer=args.short_buffer) as bridge,
    ):
        for profile in args.profiles:
            row = dict(
                profile=profile,
                seed=args.seed,
                load=os.getloadavg(),
                index=args.index,
                manifest=sha(args.input),
            )
            try:
                async with asyncio.timeout(len(audio) / 8000 + 30):
                    row.update(await capture(bridge, profile, args.seed, args.out, audio))
            except Exception as e:
                failure = e.__cause__ or e
                site = traceback.extract_tb(failure.__traceback__)[-1]
                row.update(
                    status="failed",
                    error=type(e).__name__,
                    cause=type(failure).__name__,
                    where=[Path(site.filename).name, site.name, site.lineno],
                )
            with (args.out / (profile + ".json")).open("x") as f:
                json.dump(row, f, indent=2)
            print(
                {k: v for k, v in row.items() if k not in ("network", "manifest", "audio_sha256")},
                flush=True,
            )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument("--index", type=int, default=1)
    cli.add_argument("--profiles", nargs="+", choices=PROFILES, default=PROFILES)
    cli.add_argument("--short-buffer", action="store_true")
    cli.add_argument("--seed", type=int, default=4419)
    asyncio.run(run(cli.parse_args()))
