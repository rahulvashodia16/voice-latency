"""Pace identical PCM into the real local preview processes. No paid calls or answer generation.

A preview is not an endpoint. We record when the complete words are first
available and when they last change. No candidate may see the reference,
notes, file, annotations or post-trial timing.
"""

import argparse
import asyncio
import hashlib
import json
import time
from contextlib import AsyncExitStack
from pathlib import Path

import numpy as np

from bench.decoder_screen import spelling, variant
from bench.development import sheet
from bench.device import read_inputs
from bench.transcription import edits, words
from bench.trial import durable, sha
from control.rooms import ROOT
from workers.assisted import Assisted
from workers.common import PREVIEW_ASR


class Collector:
    def __init__(self):
        self.logbook = []
        self.frames = []

    def log(self, event, **fields):
        self.logbook.append(dict(event=event, **fields))

    async def watch(self, recognizer):
        while True:
            source, data = await recognizer.receive()
            if source != "local":
                raise ValueError("Unexpected recognizer")
            self.frames.append((time.monotonic(), dict(data, sent_samples=recognizer.count // 2)))


async def open_local(stack, mode):
    rec = Assisted(None, Collector(), None, preview_asr=mode)
    stack.push_async_callback(rec.close)
    async with asyncio.timeout(12):
        await rec._prepare()
    rec.preview_enabled = True
    rec.preview = asyncio.Queue(30)
    rec.tasks.extend(
        asyncio.create_task(coro) for coro in (rec._feed(), rec._listen(), rec.trace.watch(rec))
    )
    return rec


def trial(rec, started, offset, end_ms, samples, slip, trial_id):
    events = []
    for t, ev in rec.trace.frames:
        e = dict(
            at_ms=round((t - started) * 1000, 2),
            content=ev.get("transcript", ""),
            event=ev["event"],
            sample=ev["sample"] - offset,
        )
        if "sent_samples" in ev:
            e["sent_samples"] = ev["sent_samples"] - offset
        events.append(e)
    rec.trace.frames.clear()
    record = dict(
        id=trial_id,
        mode=rec.preview_asr,
        events=events,
        diagnostics=rec.trace.logbook.copy(),
        enabled=rec.preview_enabled,
        slip_ms=round(slip * 1000, 2),
        samples=samples,
        end_ms=end_ms,
    )
    rec.trace.logbook.clear()
    return record


async def run(args):
    args.out.mkdir(parents=True, exist_ok=False)
    scenario, clips = read_inputs(args.input, 16000)
    schedule = [dict(turn=i, codec=codec) for codec in args.codec for i in range(1, len(clips) + 1)]
    impl = ("assisted", "voice_input", "recognize", "check_speech")
    plan = dict(
        schedule=schedule,
        models=args.models,
        input=sha(args.input),
        audio={t["file"]: sha(args.input.parent / t["file"]) for t in scenario["turns"]},
        sources={k: sha(ROOT / "workers" / (k + ".py")) for k in impl},
    )
    (args.out / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    async with AsyncExitStack() as stack:
        streams = [await open_local(stack, mode) for mode in args.models]
        log = stack.enter_context((args.out / "trials.jsonl").open("x"))
        for n, o in enumerate(schedule):
            i = o["turn"] - 1
            actual = variant(clips[i], o["codec"] == "PCMU")
            lead = 32000 // 2
            payload = bytes(lead) + actual + bytes(32000)
            payload += bytes(-len(payload) % 640)
            offset = (streams[0].count + lead) // 2
            started = time.monotonic()
            slip = 0
            for k in range(0, len(payload), 640):
                target = started + (k + 640) / 32000
                await asyncio.sleep(max(0, target - time.monotonic()))
                slip = max(slip, time.monotonic() - target)
                for rec in streams:
                    rec.count += 640
                    if rec.preview_enabled:
                        try:
                            rec.preview.put_nowait(payload[k : k + 640])
                        except asyncio.QueueFull:
                            rec._disable("backpressure")
            for rec in streams:
                row = trial(
                    rec,
                    started + lead / 32000,
                    offset,
                    scenario["turns"][i]["end_ms"],
                    len(actual) // 2,
                    slip,
                    n,
                )
                durable(log, {**row, "digest": hashlib.sha256(actual).hexdigest()})
            if n % 8 == 0:
                print(n + 1, "/", len(schedule), flush=True)
    if any(sha(ROOT / "workers" / (k + ".py")) != d for k, d in plan["sources"].items()):
        raise ValueError("Changed decoder during trial")


def assess(record, ref, *, tail_samples=7200):
    expected = spelling(ref)
    events = [
        e
        for e in record["events"]
        if e["content"] and 0 <= e["sample"] <= record["samples"] + tail_samples
    ]
    hits = [e for e in events if spelling(e["content"]) == expected]
    final = events[-1]["content"] if events else ""
    first = round(hits[0]["at_ms"] - record["end_ms"], 2) if hits else None
    return dict(
        id=record["id"],
        mode=record["mode"],
        enabled=record["enabled"],
        first=first,
        early=first is not None and first < 0,
        available_120=first is not None and first < 120,
        final=final,
        exact=spelling(final) == expected,
        raw_errors=edits(words(ref), words(final)),
        canonical_errors=edits(expected, spelling(final)),
        slip_ms=record["slip_ms"],
        events=len(events),
        drops=sum(e["event"] == "preview_dropped" for e in record["diagnostics"]),
        redecodes=sum(e["event"] == "preview_redecode" for e in record["diagnostics"]),
        recovered=sum(
            e["event"] == "preview_redecode" and e["recovered"] for e in record["diagnostics"]
        ),
    )


def report(out, source):
    plan = json.loads((out / "plan.json").read_text())
    if sha(source) != plan["input"] or any(
        sha(source.parent / f) != d for f, d in plan["audio"].items()
    ):
        raise ValueError("Changed reference")
    rows = json.loads(source.read_text())["turns"]
    trials = [json.loads(line) for line in (out / "trials.jsonl").read_text().splitlines()]
    table = []
    expected = [(i, m) for i in range(len(plan["schedule"])) for m in plan["models"]]
    for (i, m), block in zip(expected, trials, strict=True):
        if (i, m) != (block["id"], block["mode"]):
            raise ValueError("Invalid row")
        o = plan["schedule"][i]
        record = assess(block, rows[o["turn"] - 1]["text"])
        table.append({**o, **record})
    sheet(out / "detail.csv", table)
    totals = []
    for mode, codec in sorted({(r["mode"], r["codec"]) for r in table}):
        group = [r for r in table if r["mode"] == mode and r["codec"] == codec]
        firsts = [r["first"] for r in group if r["first"] is not None]
        totals.append(
            dict(
                mode=mode,
                codec=codec,
                n=len(group),
                ever=len(firsts),
                median_if_present=round(float(np.median(firsts)), 2) if firsts else None,
                max_slip=max(r["slip_ms"] for r in group),
                **{
                    k: sum(r[k] for r in group)
                    for k in (
                        "enabled",
                        "exact",
                        "early",
                        "available_120",
                        "raw_errors",
                        "canonical_errors",
                        "drops",
                        "redecodes",
                        "recovered",
                    )
                },
            )
        )
    sheet(out / "summary.csv", totals)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--codec", nargs="+", choices=["linear", "PCMU"], default=["linear", "PCMU"])
    p.add_argument(
        "--models", nargs="+", choices=PREVIEW_ASR, default=("small", "small-dither", "v2-dither")
    )
    options = p.parse_args()
    asyncio.run(run(options))
    report(options.out, options.input)
