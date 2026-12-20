"""Resume unattempted matched recognition batches after a terminal failure.

The original plan and rows are immutable. Reproduce the exact schedule,
including transformed audio digests, and append only after a full terminal
batch. A partial or repeated attempt must never be sent again.
"""

import argparse
import asyncio
import fcntl
import json
import time
from pathlib import Path

import aiohttp

from bench import context_probe, line_recognition
from bench.trial import durable, sha
from control.budget import CloudMeter
from workers.cloud import LEDGER


def completed(records, order, width):
    if not records or len(records) % (2 * width) or len(records) > 2 * len(order):
        raise ValueError("Incomplete recognition batch")
    if len(order) % width:
        raise ValueError("Incomplete schedule")
    n = len(records) // 2
    expected = (
        (state, job)
        for i in range(0, n, width)
        for state in ("started", "terminal")
        for job in order[i : i + width]
    )
    for (state, job), row in zip(expected, records, strict=True):
        if row.get("state") != state or any(row[k] != v for k, v in job.items()):
            raise ValueError("Changed record or order")
        if state == "terminal" and not all(isinstance(row[k], list) for k in ("events", "connections")):
            raise ValueError("Unverified terminal entry")
    return n


async def resume(root, out, paid):
    plan_file, path = out / "plan.json", out / "records.jsonl"
    if not path.is_file():
        raise ValueError("Missing recognition log")
    with path.open("a+") as log:
        fcntl.flock(log, fcntl.LOCK_EX | fcntl.LOCK_NB)
        plan = json.loads(plan_file.read_text())
        modes = line_recognition.MODES[:2] if plan["regional_only"] else line_recognition.MODES
        inputs = dict(line_recognition.waveforms(root))
        order = list(line_recognition.schedule(inputs, plan["seed"], modes))
        if (
            sha(Path(line_recognition.__file__)) != plan["driver"]
            or sha(Path(context_probe.__file__)) != plan["stream"]
            or sha(root / "input.json") != plan["manifest"]
            or plan["order"] != order
        ):
            raise ValueError("Changed recognition plan")
        log.seek(0)
        prior = log.read()
        if not prior.endswith("\n"):
            raise ValueError("Truncated recognition log")
        width = len(modes)
        cursor = completed([json.loads(r) for r in prior.splitlines()], order, width)
        print(cursor, "attempts retained,", len(order) - cursor, "unattempted", flush=True)
        if not paid or cursor == len(order):
            return
        with (out / "resumes.jsonl").open("a") as changes:
            durable(
                changes,
                dict(
                    ns=time.time_ns(),
                    skip=cursor,
                    plan=sha(plan_file),
                    prior=sha(path),
                    continuation=sha(Path(__file__)),
                ),
            )
        meter = CloudMeter(LEDGER)
        try:
            async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as client:
                for i in range(cursor, len(order), width):
                    jobs = order[i : i + width]
                    for job in jobs:
                        durable(log, dict(state="started", **job))
                    results = await asyncio.gather(
                        *(
                            line_recognition.try_one(client, meter, job, inputs[job["uid"]][job["kind"]])
                            for job in jobs
                        )
                    )
                    for row in results:
                        durable(log, dict(state="terminal", **row))
                    print(i + width, "of", len(order), flush=True)
                    if any("failure" in row for row in results):
                        raise RuntimeError("Stopped on failed recognition")
        finally:
            meter.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument("--paid", action="store_true")
    asyncio.run(resume(**vars(cli.parse_args())))
