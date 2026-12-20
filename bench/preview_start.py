"""Exercise the real optional recognizer from a cold process with a local primary sink.

Audio is paced at 20 ms. The primary sink has no network or provider delay.
This verifies startup isolation and audio continuity, not end-to-end latency.
"""

import argparse
import asyncio
import hashlib
import json
import time
from pathlib import Path

from bench.decoder_screen import variant
from bench.device import read_inputs
from bench.preview_pace import Collector
from bench.trial import durable, sha
from control.rooms import ROOT
from workers.assisted import Assisted
from workers.common import PREVIEW_ASR


class Sink:
    def __init__(self):
        self.digest = hashlib.sha256()
        self.count = 0

    async def send_bytes(self, pcm):
        self.digest.update(pcm)
        self.count += len(pcm)


class Loopback(Assisted):
    async def _socket(self, model, secondary):
        assert not secondary
        return Sink()

    async def _read(self, ws, secondary=False):
        await asyncio.Event().wait()


async def replay(model, pcm):
    trace = Collector()
    local = Loopback(None, trace, None, preview_asr=model)
    admitted = time.monotonic()
    try:
        await local.start()
        started = time.monotonic()
        local.tasks.append(asyncio.create_task(trace.watch(local)))
        slip = 0
        for i in range(0, len(pcm), 640):
            due = started + (i + 640) / 32000
            await asyncio.sleep(max(0, due - time.monotonic()))
            slip = max(slip, time.monotonic() - due)
            await local.send(pcm[i : i + 640])
        ended = time.monotonic()
        intact = local.primary.digest.hexdigest() == hashlib.sha256(
            pcm
        ).hexdigest() and local.primary.count == local.count == len(pcm)
    finally:
        await local.close()
    connected = next((r for r in trace.logbook if r["event"] == "preview_connected"), {})
    unavailable = next((r for r in trace.logbook if r["event"] == "preview_unavailable"), {})
    transcripts = [t for t, e in trace.frames if e.get("transcript")]
    return dict(
        model=model,
        primary_ready_ms=round((started - admitted) * 1000, 2),
        input_ms=len(pcm) / 32,
        max_slip_ms=round(slip * 1000, 2),
        primary_intact=intact,
        local_ready_ms=connected.get("elapsed_ms"),
        buffered_ms=connected.get("buffered_ms"),
        unavailable=unavailable.get("kind"),
        dropped=sum(r["event"] == "preview_dropped" for r in trace.logbook),
        fresh=len(transcripts),
        first_ms=round(1000 * (transcripts[0] - started), 2) if transcripts else None,
        closed_ms=round((time.monotonic() - ended) * 1000, 2),
        clean=all(t.done() for t in local.tasks)
        and (local.ears is None or local.ears.returncode is not None),
    )


async def run(args):
    scenario, frames = read_inputs(args.input, 16000)
    turn = scenario["turns"][args.turn - 1]
    data = variant(frames[args.turn - 1], False)
    pcm = bytes(22400) + data + bytes(48000)
    pcm += bytes(-len(pcm) % 640)
    args.out.mkdir(parents=True)
    plan = dict(
        models=args.models,
        turn=args.turn,
        source=sha(args.input.parent / turn["file"]),
        pcm=hashlib.sha256(pcm).hexdigest(),
        assisted=sha(ROOT / "workers/assisted.py"),
        driver=sha(Path(__file__)),
    )
    (args.out / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    with (args.out / "records.jsonl").open("x") as out:
        for model in args.models:
            row = await replay(model, pcm)
            durable(out, row)
            print(row, flush=True)
            if not (row["primary_intact"] and row["clean"]):
                raise RuntimeError("Startup isolation failed")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--turn", type=int, default=1)
    p.add_argument("--models", nargs="+", choices=PREVIEW_ASR, default=["small", "v2-retry"])
    asyncio.run(run(p.parse_args()))
