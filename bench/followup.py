"""Additional paired experiments. Never append to the original 710 trials."""

import argparse
import asyncio
import json
import random

from bench.extension import schedule
from bench.fixtures import FIXTURES
from bench.run import OUT, execute
from bench.sip import Bridge, database
from control.rooms import Lab


def sip_eagerness():
    rng = random.Random(20261218)
    rows = []
    categories = ["simple", "noise", "pause", "correction", "short", "unclear"]
    for block in range(4):
        clips = [f"dev-{cat}-0{1 + (block + i) % 2}" for i, cat in enumerate(categories)]
        rng.shuffle(clips)
        levels = ["low", "medium", "high"]
        rng.shuffle(levels)
        for i, clip in enumerate(clips):
            # Each level occurs twice in each position per block.
            order = levels[i % 3 :] + levels[: i % 3]
            for level in order:
                rows.append(
                    dict(
                        trial_id=f"R{len(rows) + 1:03}",
                        phase="sip_eagerness",
                        route="sip",
                        session_block=f"R{block + 1}",
                        pair_id=f"R{block + 1}-{clip}",
                        clip_id=clip,
                        category=clip.split("-")[1],
                        worker="livekit_realtime",
                        condition="D",
                        semantic_vad_eagerness=level,
                    )
                )
    return rows


def sip_fast(phase="sip_fast"):
    prefix = "S" if phase == "sip_fast" else "K"
    rows = schedule("validation")
    for i, row in enumerate(rows, 1):
        row.update(
            trial_id=f"{prefix}{i:03}",
            phase=phase,
            condition="G" if phase == "sip_fast" else "G5",
            route="sip",
            session_block=prefix + "1",
            pair_id=prefix + "-" + row["clip_id"],
        )
    return rows


def mixed(phase):
    rng = random.Random(20261219)
    web = phase == "mixed"
    prefix = "H" if web else "J"
    clips = [k for k in json.loads((FIXTURES / "index.json").read_text()) if k.startswith("test-")]
    if not web:
        clips = [k for k in clips if k.endswith("-01")]
    rng.shuffle(clips)
    rows = []
    for clip in clips:
        for worker in rng.sample(["livekit", "pipecat"], 2):
            rows.append(
                dict(
                    trial_id=f"{prefix}{len(rows) + 1:03}",
                    phase=phase,
                    route="browser" if web else "sip",
                    session_block=prefix + "1",
                    pair_id=prefix + "-" + clip,
                    clip_id=clip,
                    category=clip.split("-")[1],
                    worker=worker,
                    condition="H5",
                    semantic_vad_eagerness="n/a",
                )
            )
    return rows


async def run(rows):
    root = OUT / rows[0]["phase"]
    if rows[0]["route"] == "browser":
        return await execute(rows, root, paid=True, lab=Lab(paid=True, meter_speech=True))
    async with database() as redis:
        lab = Lab(paid=True, redis=redis, meter_speech=True)
        await execute(rows, root, paid=True, lab=lab, caller_factory=lambda: Bridge(lab), route="sip")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "phase", choices=["sip_eagerness", "sip_fast", "mixed", "sip_mixed", "sip_priority"]
    )
    parser.add_argument("--paid", action="store_true", required=True)
    args = parser.parse_args()
    if args.phase == "sip_eagerness":
        plan = sip_eagerness()
    elif args.phase in ("sip_fast", "sip_priority"):
        plan = sip_fast(args.phase)
    else:
        plan = mixed(args.phase)
    asyncio.run(run(plan))
