"""Paced regional primary endpoints with acoustic observation only.

No text generation, note access, preview, caller metadata or playback in the
probe. Never interpret a gate here as an answer. Study design and conditions
are in results/engineering/end-confidence/PROTOCOL.md.
"""

import argparse
import asyncio
import csv
import hashlib
import json
import math
import os
import random
import statistics
import time
from pathlib import Path

import aiohttp
import numpy as np

from bench.device import read_inputs
from bench.transcription import edits, words
from bench.trial import durable, sha
from control.admission import RecordedMeter
from workers.adaptive import Adaptive, Draft
from workers.assisted import Assisted
from workers.cloud import LEDGER, PAUSE
from workers.turn_policy import Floor

CONDITIONS = {
    "ordinary": (Assisted.end_confidence, False),
    "patient": (0.95, False),
    "guarded": (Assisted.end_confidence, True),
    "both": (0.95, True),
}
MANIFESTS = {
    "rishi": "runs/inputs/challenge-1/clean/input.json",
    "daniel": "runs/inputs/challenge-2/clean/input.json",
    "ambiguity": "runs/inputs/fresh-clarify/1/input.json",
    "public": "bench/callers/public/input.json",
}
LEAD = 400
TAIL = 3400
SEED = 163580
PLAN = Path("results/engineering/end-confidence/PROTOCOL.md")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pack(clips):
    """Pacing does not depend on any speech marks or reference texts."""
    tape = bytearray()
    cuts = []
    for clip in clips:
        raw = np.rint(np.clip(clip, -1, 1) * 32767).astype("<i2").tobytes()
        if not 0 < len(raw) <= 32000 * 30:
            raise ValueError("Only short microphone clips")
        left = len(tape) // 32
        tape += bytes(32 * LEAD) + raw + bytes(32 * TAIL)
        tape += bytes(-len(tape) % 640)
        cuts.append((left, len(tape) // 32))
    return bytes(tape), cuts


def snapshot():
    rng = random.Random(SEED)
    blocks, sources = [], {}
    for name, path in MANIFESTS.items():
        manifest = Path(path)
        original = sha(manifest)
        sheet, audio = read_inputs(manifest, 16000)
        tape, cuts = pack(audio)
        if not cuts or sha(manifest) != original:
            raise ValueError("No input or changed input")
        sources[name] = (tape, sheet["turns"])
        blocks.append(
            dict(
                name=name,
                order=rng.sample(list(CONDITIONS), len(CONDITIONS)),
                cuts=cuts,
                sha256=digest(tape),
                manifest=original,
                duration_ms=len(tape) // 32,
            )
        )
    paths = [Path(__file__), Path("bench/device.py"), Path("bench/transcription.py"), PLAN]
    paths.extend(
        Path("workers", x + ".py")
        for x in ("adaptive", "voice_input", "turn_policy", "end_guard", "cloud", "assisted")
    )
    spec = dict(
        seed=SEED,
        conditions=CONDITIONS,
        blocks=blocks,
        lead_ms=LEAD,
        tail_ms=TAIL,
        model=Assisted.model,
        source={str(p.resolve().relative_to(Path.cwd())): sha(p) for p in paths},
    )
    return json.loads(json.dumps(spec)), sources


class Trace:
    ended = False
    start = None

    def __init__(self, record):
        self.record = record

    def log(self, event, **data):
        if event == "reservations":
            self.record["micros"] = data["micros"].get("deepgram", {}).get("reserved", 0)
        elif event == "stt_connected":
            self.record["models"] = data["models"]
            if "offset_ms" in self.record:
                self.record["connected_offset_ms"] = data["offset_ms"]
        elif event == "permit_end":
            self.record["close_known"] = data["certain"]
        elif event in {
            "manual_end_deferred",
            "manual_end_requested",
            "flux_trigger",
            "candidate",
            "minimum_pause",
            "withheld",
            "resumed",
        }:
            self.record["events"].append(
                dict(
                    event=event,
                    at=round((time.monotonic() - self.start) * 1000, 3),
                    **data,
                )
            )


class Probe(Adaptive):
    """Drive production mic send, pending input, coverage and force code.

    Keep only the minimum acoustic wait. Observe each primary turn separately,
    even if a live answer would later join two. No answer, service for language
    or speech, or call history is constructed.
    """

    def __init__(self, stream, trace, guard):
        self.input, self.trace = stream, trace
        self.speech = None  # No TTS requests exist to retire on a revision.
        self.strategy, self.threshold = "assisted", PAUSE["high"]
        self.guard_last_word = guard
        self.clarify_missed = False
        self.native_end = self.join_previews = self.barged = False
        self.max_drafts = 8
        self.note_sounds = self.controls = self.interjection = self.playout = None
        self._stall_timer = self.turn = self.packet_window = None
        self.finished, self.epoch = -1, 0
        self.floor, self.mic = Floor(), bytearray()
        self.drafts, self.audio, self.tasks = {}, {}, set()
        self.clear()

    def propose(self, *args, **kwargs):
        pass  # No LLM or TTS in this diagnostic.

    def _start(self, index):
        if self.selected is not None and self.final is None:
            self.trace.log("withheld", turn=self.turn, resumed=self.floor.resumed)
            self.clear()
        return super()._start(index)

    def select(self, text, scores=()):
        self.selected = Draft(text, text)
        self.selected_at = time.monotonic()
        self.trace.log(
            "candidate",
            turn=self.turn,
            text=text,
            covered_ms=self.decoded_ms,
            received_ms=self.floor.total,
            resumed=self.floor.resumed,
            quiet_ms=self.floor.quiet,
        )

    def _can_commit(self):
        if self.floor.resumed:
            if time.monotonic() - self.selected_at >= 3:
                self.trace.log("withheld", turn=self.turn, resumed=True)
                self.clear()
            return False
        return self.floor.quiet >= self.threshold

    def confirm(self):
        self.final = self.selected
        self.trace.log("minimum_pause", turn=self.turn, quiet_ms=self.floor.quiet)
        return "end", ""

    async def observe(self):
        async for _ in self.events():
            pass


async def play(probe, tape, result):
    hasher = hashlib.sha256()
    listener = asyncio.create_task(probe.observe())
    try:
        for i in range(0, len(tape), 640):
            due = probe.trace.start + (i + 640) / 32000
            await asyncio.sleep(max(0, due - time.monotonic()))
            if listener.done():
                listener.result()
                raise RuntimeError("Listener ended")
            block = tape[i : i + 640]
            await probe.send(block)
            hasher.update(block)
            slip = (time.monotonic() - due) * 1000
            result["slip_ms"] = max(result["slip_ms"], round(slip, 3))
        await asyncio.sleep(0.25)
        if listener.done():
            listener.result()
            raise RuntimeError("Listener ended")
    finally:
        result["sent"] = hasher.hexdigest()
        listener.cancel()
        await asyncio.gather(listener, return_exceptions=True)


async def connect(client, name, condition, *, variant=None):
    result = dict(name=name, condition=condition, events=[], slip_ms=0)
    trace = Trace(result)
    meter = RecordedMeter(LEDGER, trace)
    try:
        stream = Assisted(client, trace, meter)
        if variant is None:
            stream.end_confidence, guard = CONDITIONS[condition]
        else:
            stream.end_confidence, stream.offset_ms = variant
            guard = False
            result.update(offset_ms=stream.offset_ms, threshold=stream.end_confidence)
        probe = Probe(stream, trace, guard)
        stream.started = time.monotonic()
        try:
            async with asyncio.timeout(10):
                stream.primary = await stream._socket(stream.model, False)
            result["setup_ms"] = round(1000 * (time.monotonic() - stream.started), 3)
            stream.tasks.append(asyncio.create_task(stream._read(stream.primary)))
        except (OSError, aiohttp.ClientError, ValueError, RuntimeError, TimeoutError) as error:
            if "spending limit" in str(error):
                raise
            result["error"] = type(error).__name__
        return probe, result
    except BaseException:
        meter.close()
        raise


async def run_stream(probe, result, tape, start):
    try:
        if "error" not in result:
            probe.trace.start = start
            async with asyncio.timeout(len(tape) / 32000 + 4):
                await play(probe, tape, result)
            if result["sent"] != digest(tape):
                raise ValueError("Different microphone")
    except (OSError, aiohttp.ClientError, RuntimeError, ValueError, TimeoutError) as error:
        if "spending limit" in str(error):
            raise
        result["error"] = type(error).__name__
    finally:
        try:
            await probe.input.close()
        finally:
            probe.input.meter.close()


async def block(client, file, spec, tape):
    durable(file, {"state": "started", "name": spec["name"], "stamp": time.time()})
    opened = await asyncio.gather(
        *(
            connect(client, spec["name"], key, variant=spec.get("variants", {}).get(key))
            for key in spec["order"]
        ),
        return_exceptions=True,
    )
    aborted = [x for x in opened if isinstance(x, BaseException)]
    if aborted:
        for item in opened:
            if isinstance(item, tuple):
                probe, _ = item
                try:
                    await probe.input.close()
                finally:
                    probe.input.meter.close()
        raise aborted[0]
    start = time.monotonic() + 0.04
    done = await asyncio.gather(
        *(run_stream(probe, result, tape, start) for probe, result in opened),
        return_exceptions=True,
    )
    for (_, row), problem in zip(opened, done, strict=True):
        if problem:
            row["error"] = type(problem).__name__
        durable(file, dict(row, state="finished"))
    print(spec["name"], len(opened), "streams, errors", sum("error" in r for _, r in opened), flush=True)
    for problem in done:
        if problem:
            raise problem
    if all("error" in row for _, row in opened):
        raise RuntimeError("All streams failed")


async def record(dest, paid):
    plan, sources = snapshot()
    offers = sum(len(b["cuts"]) for b in plan["blocks"]) * len(CONDITIONS)
    initial = sum(math.ceil((2 + b["duration_ms"] / 1000) / 60) for b in plan["blocks"])
    print(
        offers, "planned offers, nominal USD", round(initial * len(CONDITIONS) * Assisted.rate / 1e6, 3)
    )
    if not paid:
        return
    if not os.environ.get("DEEPGRAM_API_KEY"):
        raise ValueError("Missing Deepgram configuration")
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    with (dest / "plan.json").open("x") as file:
        durable(file, plan)
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as client:
        with (dest / "observations.jsonl").open("x") as file:
            for spec in plan["blocks"]:
                await block(client, file, spec, sources[spec["name"]][0])


def analyze(events, target, end, ok):
    """Use independent speech marks only after the live screen."""
    primary = [e for e in events if e["event"] == "flux_trigger"]
    selected = [e for e in events if e["event"] == "candidate"]
    gates = [e for e in events if e["event"] == "minimum_pause"]
    text = " ".join(e["text"] for e in selected)
    correct = words(target)
    if not correct:
        raise ValueError("Empty reference")
    distance = edits(correct, words(text))
    ready = bool(
        ok
        and len(primary) == len(selected) == len(gates) == 1
        and gates[0]["turn"] == selected[0]["turn"]
        and gates[0]["at"] >= selected[0]["at"]
    )
    before = any(e["at"] < end for e in gates)
    delta = round(gates[0]["at"] - end, 3) if ready else None
    counts = [e["event"] for e in events]
    return dict(
        valid_stream=int(ok),
        finals=len(primary),
        manual=sum(p["trigger"] == "manual" for p in primary),
        native=sum(p["trigger"] == "model" for p in primary),
        timeout=sum(p["trigger"] == "timeout" for p in primary),
        requests=counts.count("manual_end_requested"),
        deferrals=counts.count("manual_end_deferred"),
        splits=int(len(primary) > 1),
        missing=int(not selected),
        blank=int(len(primary) > len(selected)),
        resumed=int(any(e.get("resumed") for e in selected)),
        withheld=int("withheld" in counts),
        gates=len(gates),
        early=int(before),
        no_gate=int(not gates),
        first_end_ms=round(primary[0]["at"] - end, 3) if primary else None,
        last_end_ms=round(primary[-1]["at"] - end, 3) if primary else None,
        single_gate_ms=delta,
        nonnegative_single=int(ready and not before),
        exact=int(ok and not distance),
        exact_ready=int(ready and not distance and not before),
        opportunity=int(ready and not distance and 0 <= delta < 400),
        edits=distance,
        reference_words=len(correct),
        recognized=text,
    )


def summarize(rows):
    totals = {
        k: sum(row[k] for row in rows)
        for k, v in rows[0].items()
        if type(v) is int and not k.endswith("_ms") and k != "index"
    }
    gaps = sorted(row["single_gate_ms"] for row in rows if row["nonnegative_single"])
    return dict(
        n=len(rows),
        **totals,
        p50_ms=round(statistics.median(gaps), 3) if gaps else None,
        p95_ms=gaps[math.ceil(0.95 * len(gaps)) - 1] if gaps else None,
    )


def export(path, rows):
    with path.open("x", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def score(plan, sources, records):
    details, summary = [], []
    expected = {(b["name"], a) for b in plan["blocks"] for a in b["order"]}
    collected = {}
    for row in records:
        if row["state"] == "started":
            continue
        key = row["name"], row["condition"]
        if key not in expected or key in collected or row["state"] != "finished":
            raise ValueError("Unexpected offer")
        collected[key] = row
    for spec in plan["blocks"]:
        name = spec["name"]
        tape, turns = sources[name]
        if digest(tape) != spec["sha256"]:
            raise ValueError("Different input")
        for condition in spec["order"]:
            result = collected.get((name, condition), dict(error="missing", events=[]))
            ok = not result.get("error") and result.get("sent") == spec["sha256"]
            if not ok and "error" not in result:
                raise ValueError("Bad transmission hash")
            rows = []
            for i, (turn, (left, right)) in enumerate(zip(turns, spec["cuts"], strict=True), 1):
                end = left + plan["lead_ms"] + turn["end_ms"]
                tail = 250 if i == len(turns) else 0
                events = [e for e in result["events"] if left <= e["at"] < right + tail]
                rows.append(
                    dict(
                        name=name,
                        condition=condition,
                        index=i,
                        **analyze(events, turn["text"], end, ok),
                    )
                )
            summary.append(
                dict(
                    name=name,
                    condition=condition,
                    **summarize(rows),
                    slip_ms=result.get("slip_ms"),
                    setup_ms=result.get("setup_ms"),
                    micros=result.get("micros"),
                    error=result.get("error"),
                    models=json.dumps(result.get("models"), separators=(",", ":")),
                )
            )
            details.extend(rows)
    return details, summary


def report(dest, out):
    plan, sources = snapshot()
    if plan != json.loads((dest / "plan.json").read_text()):
        raise ValueError("Code, input or schedule mismatch")
    records = [json.loads(line) for line in (dest / "observations.jsonl").read_text().splitlines()]
    details, summary = score(plan, sources, records)
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (out / "sources.json").open("x") as file:
        json.dump(dict(plan=plan, recordings=sha(dest / "observations.jsonl")), file, indent=2)
        file.write("\n")
    export(out / "summary.csv", summary)
    export(out / "detail.csv", details)
    print(len(details), "observations,", sum(x["micros"] or 0 for x in summary), "micros")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("dest", type=Path)
    action = ap.add_mutually_exclusive_group()
    action.add_argument("--report", type=Path)
    action.add_argument("--paid", action="store_true")
    args = ap.parse_args()
    os.umask(0o077)
    if args.report:
        report(args.dest, args.report)
    else:
        asyncio.run(record(args.dest, args.paid))


if __name__ == "__main__":
    main()
