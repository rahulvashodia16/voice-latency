"""Balance once-per-connection audio offsets. No caller marks are used by the live probe."""

import argparse
import asyncio
import itertools
import json
import math
import os
import random
from pathlib import Path

import aiohttp

from bench import end_confidence as endpoints
from bench.trial import durable, sha
from workers.assisted import Assisted

SEED = 804319
LEVELS = (70, 80)
OFFSETS = (0, 20, 40, 60)
PROTOCOL = Path("results/engineering/phase/PROTOCOL.md")


def design(old, items):
    source = dict(old["source"])
    for p in (Path("bench/phase_probe.py"), Path("bench/end_confidence.py"), PROTOCOL):
        source[str(p)] = sha(p)
    plan = dict(
        seed=SEED,
        blocks=[],
        source=source,
        lead_ms=old["lead_ms"],
        tail_ms=old["tail_ms"],
        model=old["model"],
    )
    sources = {}
    rng = random.Random(SEED)
    for i, b in enumerate(old["blocks"]):
        source_name = b["name"]
        for threshold in LEVELS[::-1] if i % 2 else LEVELS:
            name = f"{source_name}-{threshold}"
            variants = {f"pad-{delay}": [threshold / 100, delay] for delay in OFFSETS}
            order = rng.sample(list(variants), len(variants))
            plan["blocks"].append(
                dict(
                    b, name=name, source=source_name, order=order, threshold=threshold, variants=variants
                )
            )
            sources[name] = items[source_name]
    return plan, sources


async def run(path, paid):
    plan, inputs = design(*endpoints.snapshot())
    n = sum(len(b["cuts"]) * len(b["order"]) for b in plan["blocks"])
    price = (
        sum(
            len(b["order"]) * math.ceil((b["duration_ms"] + max(OFFSETS) + 2000) / 60000)
            for b in plan["blocks"]
        )
        * Assisted.rate
    )
    print(n, "audio offers, nominal USD", price / 1e6, flush=True)
    if not paid:
        return
    if not os.environ.get("DEEPGRAM_API_KEY"):
        raise ValueError("Missing recognition key")
    path.mkdir(mode=0o700, parents=True, exist_ok=False)
    with (path / "plan.json").open("x") as f:
        durable(f, plan)
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as client:
        with (path / "observations.jsonl").open("x") as f:
            for b in plan["blocks"]:
                await endpoints.block(client, f, b, inputs[b["name"]][0])


def process(plan, inputs, records):
    lookup = {b["name"]: b for b in plan["blocks"]}
    for r in records:
        if r["state"] != "finished" or r.get("error"):
            continue
        expected = lookup[r["name"]]["variants"][r["condition"]]
        if [r["threshold"], r["connected_offset_ms"]] != expected or r["offset_ms"] != expected[1]:
            raise ValueError("Changed threshold or sample offset")
    detail, streams = endpoints.score(plan, inputs, records)
    for item in detail:
        spec = lookup[item["name"]]
        pad = spec["variants"][item["condition"]][1]
        start = spec["cuts"][item["index"] - 1][0] + plan["lead_ms"]
        item.update(
            source=spec["source"],
            threshold_pct=spec["threshold"],
            pad_ms=pad,
            phase_ms=(start + pad) % 80,
        )
    return detail, streams


def comparison(details):
    for level in LEVELS:
        subset = [r for r in details if r["threshold_pct"] == level]
        for group in ("all", *sorted({r["source"] for r in subset})):
            rows = [r for r in subset if group == "all" or r["source"] == group]
            for by in ("pad_ms", "phase_ms"):
                for offset in OFFSETS:
                    batch = [
                        {k: v for k, v in r.items() if k not in {"phase_ms", "pad_ms", "threshold_pct"}}
                        for r in rows
                        if r[by] == offset
                    ]
                    if len(batch) * 4 != len(rows) or len(
                        {(r["name"], r["index"]) for r in batch}
                    ) != len(batch):
                        raise ValueError("Unmatched phase groups")
                    yield dict(
                        threshold=level, group=group, by=by, offset=offset, **endpoints.summarize(batch)
                    )


def sensitivity(rows):
    def key(r):
        return (r["name"], r["index"])

    for (name, number), batch in itertools.groupby(sorted(rows, key=key), key=key):
        group = list(batch)
        first = group[0]
        if sorted(r["pad_ms"] for r in group) != list(OFFSETS):
            raise ValueError("Unbalanced waveform")
        yield dict(
            name=name,
            index=number,
            source=first["source"],
            threshold=first["threshold_pct"],
            valid=sum(r["valid_stream"] for r in group),
            ready=sum(r["exact_ready"] for r in group),
            early=sum(r["early"] for r in group),
            opportunities=sum(r["opportunity"] for r in group),
            no_gate=sum(r["no_gate"] for r in group),
            distinct_words=len({r["recognized"] for r in group}),
        )


def report(path, dest):
    plan, inputs = design(*endpoints.snapshot())
    if json.loads((path / "plan.json").read_text()) != plan:
        raise ValueError("Source or design changed")
    records = [json.loads(x) for x in (path / "observations.jsonl").read_text().splitlines()]
    details, streams = process(plan, inputs, records)
    tables = dict(
        details=details,
        streams=streams,
        summary=list(comparison(details)),
        variation=list(sensitivity(details)),
    )
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    for k, table in tables.items():
        endpoints.export(dest / (k + ".csv"), table)
    with (dest / "sources.json").open("x") as f:
        json.dump(dict(plan=plan, observations=sha(path / "observations.jsonl")), f, indent=2)
        f.write("\n")
    print(len(details), "offers,", sum(x["micros"] or 0 for x in streams), "micros")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("path", type=Path)
    act = ap.add_mutually_exclusive_group()
    act.add_argument("--paid", action="store_true")
    act.add_argument("--report", type=Path)
    args = ap.parse_args()
    os.umask(0o077)
    if args.report:
        report(args.path, args.report)
    else:
        asyncio.run(run(args.path, args.paid))
