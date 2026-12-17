"""Deliberately change a question 300 ms after the first strong sample of the reply."""

import argparse
import asyncio
import json
from pathlib import Path

from bench.run import OUT, execute


def schedule(conditions):
    rows = []
    for i in range(5):
        for worker, condition in list(conditions.items())[:: 1 if i % 2 == 0 else -1]:
            rows.append(
                dict(
                    trial_id=f"I{len(rows) + 1:02}",
                    session_block=f"I{i + 1}",
                    pair_id=f"I{i + 1}",
                    phase="barge",
                    clip_id="dev-simple-01",
                    category="barge",
                    worker=worker,
                    condition=condition,
                    semantic_vad_eagerness="n/a",
                )
            )
    return rows


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--paid", action="store_true", required=True)
    cli.add_argument("--freeze", type=Path, default=OUT / "freeze.json")
    args = cli.parse_args()
    choices = json.loads(args.freeze.read_text())["conditions"]
    asyncio.run(execute(schedule(choices), OUT / "barge", paid=True, interrupt="interrupt"))
