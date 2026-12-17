"""Independent paired tests. These settings are never candidates in the main comparison."""

import argparse
import asyncio
import json
import random

from bench.fixtures import FIXTURES
from bench.run import OUT, execute


def schedule(phase):
    rng = random.Random(20261217)
    rows = []
    if phase == "preempt":
        clips = [k for k in json.loads((FIXTURES / "index.json").read_text()) if k.startswith("dev-")]
        settings = ["B2", "E"]
        agents = ["livekit"]
        prefix = "E"
    else:
        clips = [k for k in json.loads((FIXTURES / "extra.json").read_text()) if k.startswith("extra-")]
        settings = ["N", "F"]
        agents = ["livekit", "pipecat"]
        prefix = "X"
        if phase in ("check", "gatecheck"):
            clips = (
                ["extra-01", "extra-03"]
                if phase == "gatecheck"
                else ["extra-01", "extra-09", "extra-12"]
            )
            settings, prefix = (["G"], "Z") if phase == "gatecheck" else (["F"], "Y")
        elif phase == "endpoint":
            settings, prefix = ["F", "G"], "Q"
        elif phase == "validation":
            clips = [
                k for k in json.loads((FIXTURES / "extra.json").read_text()) if k.startswith("fresh-")
            ]
            settings, prefix = ["G"], "V"
    rng.shuffle(clips)
    for clip in clips:
        options = [(w, c) for w in agents for c in settings]
        rng.shuffle(options)
        for worker, c in options:
            category = (
                clip.split("-")[1]
                if clip.startswith("dev")
                else (
                    "hours"
                    if int(clip[-2:]) <= 8
                    else "revision"
                    if int(clip[-2:]) <= 10
                    else "fallback"
                )
            )
            rows.append(
                dict(
                    trial_id=f"{prefix}{len(rows) + 1:03}",
                    session_block=prefix + "1",
                    pair_id=prefix + clip,
                    phase=phase,
                    clip_id=clip,
                    category=category,
                    worker=worker,
                    condition=c,
                    semantic_vad_eagerness="n/a",
                )
            )
    return rows


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument(
        "phase", choices=("predict", "preempt", "check", "gatecheck", "endpoint", "validation")
    )
    cli.add_argument("--paid", action="store_true", required=True)
    cli.add_argument("--name")
    args = cli.parse_args()
    if args.name and not args.name.isalnum():
        cli.error("Use alphanumeric names.")
    asyncio.run(execute(schedule(args.phase), OUT / (args.name or args.phase), paid=True))
