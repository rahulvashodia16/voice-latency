"""Serial, counterbalanced private decoder replays. No primary, endpoint, or voice.

Replay identical 20 ms microphone packets in a fresh decoder per block. The
child only receives a thread count and an unmarked byte stream. The alternate
thread count changes no VAD, model, retry, freshness or selection threshold.
The separate context comparison changes only how much received quiet clears
the private audio snapshot. It cannot grant permission to speak.
"""

import argparse
import asyncio
import json
import os
import resource
import statistics
import time
from pathlib import Path

from bench.decoder_screen import variant
from bench.development import sheet
from bench.device import read_inputs
from bench.preview_pace import Collector, assess, trial
from bench.trial import durable, sha
from control.rooms import ROOT, child_env
from workers.assisted import Assisted
from workers.recognize import WAIT_MS, confirmation_delay

CHILD = """
import sys
from pipecat.audio.vad.silero import SileroVADAnalyzer
from workers.check_speech import decoder
from workers.recognize import private_preview
if int(sys.argv[2]):
    from functools import partial
    import workers.recognize as module
    module.recognize = partial(module.recognize, question_ms=int(sys.argv[2]))
model = decoder('v2', threads=int(sys.argv[1]))
vad = SileroVADAnalyzer()
vad.set_sample_rate(16000)
print('ready', flush=True)
private_preview(sys.stdin.buffer, model, vad, sys.stdout, timed=True, retry_empty=True)
"""


def schedule(turns, context=False, threads=1):
    if turns < 2:
        raise ValueError("Need a conversation")
    indexes = list(range(turns))
    if context:
        short = WAIT_MS["high"]
        long = confirmation_delay(None, "Statement.")
        return [
            dict(block=i, threads=threads, gap=g, order=indexes if i <= 2 else indexes[::-1])
            for i, g in enumerate((short, long, long, short), 1)
        ]
    return [
        dict(block=i, threads=t, order=indexes if i <= 2 else indexes[::-1])
        for i, t in enumerate((3, 1, 1, 3), 1)
    ]


def cpu():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


async def exercise(stream, samples, turn, number):
    lead = 16000
    signal = variant(samples, False)
    payload = bytes(lead) + signal + bytes(32000)
    payload += bytes(-len(payload) % 640)
    start = time.monotonic()
    offset = (stream.count + lead) // 2
    slip = 0
    for i in range(0, len(payload), 640):
        target = start + (i + 640) / 32000
        await asyncio.sleep(max(0, target - time.monotonic()))
        slip = max(slip, time.monotonic() - target)
        stream.count += 640
        if stream.preview_enabled:
            try:
                stream.preview.put_nowait(payload[i : i + 640])
            except asyncio.QueueFull:
                stream._disable("backpressure")
    return trial(stream, start + lead / 32000, offset, turn["end_ms"], len(signal) // 2, slip, number)


async def block(source, clips, spec, log):
    stream = Assisted(None, Collector(), None, preview_asr="v2-retry")
    t = time.monotonic()
    start_cpu = cpu()
    data = []
    try:
        stream.ears = await asyncio.create_subprocess_exec(
            ROOT / "workers/pipecat/.venv/bin/python",
            "-c",
            CHILD,
            str(spec["threads"]),
            str(spec.get("gap", 0)),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            env=child_env(),
        )
        async with asyncio.timeout(30):
            if await stream.ears.stdout.readline() != b"ready\n":
                raise RuntimeError("Decoder startup failed")
        ready = time.monotonic()
        stream.preview_enabled = True
        stream.preview = asyncio.Queue(30)
        stream.tasks.extend(
            asyncio.create_task(job)
            for job in (stream._feed(), stream._listen(), stream.trace.watch(stream))
        )
        for i in spec["order"]:
            turn = source["turns"][i]
            raw = await exercise(stream, clips[i], turn, i + 1)
            row = dict(
                block=spec["block"],
                threads=spec["threads"],
                gap=spec.get("gap", WAIT_MS["high"]),
                load=round(os.getloadavg()[0], 2),
            )
            durable(log, {**row, **raw})
            data.append({**row, **assess(raw, turn["text"])})
    finally:
        await stream.close()
    stats = dict(
        block=spec["block"],
        threads=spec["threads"],
        gap=spec.get("gap", WAIT_MS["high"]),
        turns=len(data),
        load_median=round(statistics.median(x["load"] for x in data), 2),
        startup_ms=round((ready - t) * 1000, 1),
        child_cpu_s=round(cpu() - start_cpu, 2),
        wall_s=round(time.monotonic() - t, 2),
        max_slip_ms=max(x["slip_ms"] for x in data),
        ever=sum(x["first"] is not None for x in data),
        **{
            k: sum(x[k] for x in data)
            for k in (
                "early",
                "available_120",
                "exact",
                "drops",
                "canonical_errors",
                "events",
                "enabled",
            )
        },
    )
    return data, stats


async def run(manifest, dest, context=False, threads=1):
    source, clips = read_inputs(manifest, 16000)
    plan = schedule(len(clips), context, threads)
    files = [Path(__file__), Path("bench/preview_pace.py"), manifest]
    files.extend(
        Path("workers", f"{n}.py") for n in ("assisted", "voice_input", "recognize", "check_speech")
    )
    files.extend(manifest.parent / r["file"] for r in source["turns"])
    hashes = {str(p): sha(p) for p in files}
    dest.mkdir(parents=True, exist_ok=False)
    (dest / "plan.json").write_text(json.dumps(dict(order=plan, hashes=hashes), indent=2) + "\n")
    rows = []
    totals = []
    with (dest / "observed.jsonl").open("x") as log:
        for spec in plan:
            data, stats = await block(source, clips, spec, log)
            rows.extend(data)
            totals.append(stats)
            print(stats, flush=True)
    if hashes != {str(p): sha(p) for p in files}:
        raise RuntimeError("Input or implementation changed")
    sheet(dest / "summary.csv", totals)
    sheet(dest / "turns.csv", rows)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("manifest", type=Path)
    cli.add_argument("dest", type=Path)
    cli.add_argument("--context", action="store_true")
    cli.add_argument(
        "--threads", type=int, choices=(1, 3), default=1, help="Fixed across the context test only"
    )
    asyncio.run(run(**vars(cli.parse_args())))
