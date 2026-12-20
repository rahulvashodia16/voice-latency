"""Matched OpenAI stream scheduling experiment with real project reservations."""

import argparse
import asyncio
import itertools
import json
import math
import os
import random
import statistics
import time
from collections import Counter, defaultdict
from contextlib import AsyncExitStack
from contextvars import ContextVar
from pathlib import Path

import aiohttp

from bench.development import sheet
from bench.reply_policy import CASES
from bench.trial import durable, sha
from control.admission import RecordedMeter, optional_work
from workers.answer import boundary, instructions
from workers.cloud import LEDGER
from workers.tiers import DEFAULT, charge, request_body
from workers.voice_input import auth
from workers.voice_streams import Channel

SEED = 334801
ARMS = ("solo", "shared", "separate")
PROTOCOL = "results/engineering/development/socket-load/PROTOCOL.md"
FILES = (
    PROTOCOL,
    "bench/socket_load.py",
    "bench/reply_policy.py",
    "workers/answer.py",
    "workers/voice_streams.py",
    "workers/voice_input.py",
    "workers/tiers.py",
    "control/admission.py",
    "control/budget.py",
)
CURRENT = ContextVar("socket_request", default=None)


def design():
    rng = random.Random(SEED)
    schedule = []
    loads = [1, 2]
    rng.shuffle(loads)
    for load in loads:
        cases = list(range(len(CASES)))
        rng.shuffle(cases)
        orders = list(itertools.permutations(ARMS))
        for n, index in enumerate(cases):
            if n % 6 == 0:
                rng.shuffle(orders)
            for arm in orders[n % 6]:
                schedule.append(dict(case=index + 1, arm=arm, load=load, target_socket=n % 2))
    return dict(seed=SEED, profile=DEFAULT, sources={k: sha(Path(k)) for k in FILES}, trials=schedule)


def requests(spec):
    notes, target = CASES[spec["case"] - 1]
    parts = target.split()
    answer_socket = spec["target_socket"]
    early_socket = answer_socket if spec["arm"] == "shared" else 1 - answer_socket
    for i in range(0 if spec["arm"] == "solo" else -spec["load"], 1):
        text = " ".join(parts[: len(parts) * (3 + i) // 3]) if i else target
        body = request_body(
            DEFAULT, [dict(role="system", content=instructions(notes)), dict(role="user", content=text)]
        )
        yield i * 90, early_socket if i else answer_socket, body


class Trace:
    def log(self, event, **fields):
        if event == "provider_sent" and (state := CURRENT.get()) is not None:
            state["sent"] = time.monotonic()


async def generate(meter, channels, params, origin):
    offset, lane, body = params
    channel = channels[lane]
    due = origin + offset / 1000
    await asyncio.sleep(max(0, due - time.monotonic()))
    start = time.monotonic()
    occupancy = [len(x.pending) for x in channels]
    state = {}
    usage = {}
    text = ""
    error = ""
    ticket = CURRENT.set(state)
    task = optional_work.set(offset < 0)
    try:

        def reserve():
            return charge(meter, body, lambda **values: usage.update(values))

        async with asyncio.timeout(13):
            async for e in channel.request(body, before_send=reserve):
                if e["type"] == "response.output_text.delta" and e["delta"]:
                    now = time.monotonic()
                    state.setdefault("first", now)
                    text += e["delta"]
                    if boundary(text):
                        state.setdefault("unit", now)
        if usage.get("status") != "response.completed" or not text.strip():
            raise ValueError("Incomplete text request")
        done = time.monotonic()
        state["done"] = done
        state.setdefault("unit", done)
    except Exception as exc:
        error = type(exc).__name__
    finally:
        optional_work.reset(task)
        CURRENT.reset(ticket)

    def elapsed(name, key=None):
        since = due if key is None else state.get(key)
        if name in state and since is not None:
            return round(1000 * (state[name] - since), 3)

    return dict(
        offset_ms=offset,
        socket=lane,
        active_here=occupancy[lane],
        active_all=sum(occupancy),
        slip_ms=round((start - due) * 1000, 3),
        send_ms=elapsed("sent"),
        first_ms=elapsed("first"),
        unit_ms=elapsed("unit"),
        done_ms=elapsed("done"),
        sent_to_first_ms=elapsed("first", "sent"),
        sent_to_last_ms=elapsed("done", "sent"),
        status=usage.get("status"),
        tier=usage.get("tier"),
        model=usage.get("model"),
        chars=len(text),
        error=error,
    )


async def run(out, paid):
    plan = design()
    print(
        len(plan["trials"]),
        "matched target requests",
        sum(len(list(requests(t))) for t in plan["trials"]),
        "requests total",
    )
    if not paid:
        return
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    with (out / "plan.json").open("x") as f:
        durable(f, plan)
    async with AsyncExitStack() as stack:
        meter = RecordedMeter(LEDGER, Trace())
        stack.callback(meter.close)
        client = await stack.enter_async_context(
            aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())
        )
        channels = []
        for _ in range(2):
            chan = Channel(client, "openai", "wss://api.openai.com/v1/responses", auth())
            chan.admission = meter.admission
            channels.append(await stack.enter_async_context(chan))
        with (out / "log.jsonl").open("x") as log:
            for i, spec in enumerate(plan["trials"]):
                durable(log, dict(i=i, state="started", **spec))
                origin = time.monotonic() + 0.2
                rows = await asyncio.gather(
                    *(generate(meter, channels, p, origin) for p in requests(spec))
                )
                durable(log, dict(i=i, state="finished", rows=rows))
                if (i + 1) % 18 == 0:
                    print(i + 1, "target attempts", flush=True)
                if any(r["error"] for r in rows):
                    if any(c.pending for c in channels):
                        raise RuntimeError("Provider failure with active reservations")
        with (out / "ledger.json").open("x") as f:
            durable(f, meter.ledger())


def validate(out):
    plan = design()
    if json.loads((out / "plan.json").read_text()) != plan:
        raise ValueError("Plan or source drift")
    log = [json.loads(line) for line in (out / "log.jsonl").read_text().splitlines()]
    if len(log) != 2 * len(plan["trials"]):
        raise ValueError("Missing trial")
    for i, spec in enumerate(plan["trials"]):
        start, stop = log[2 * i : 2 * i + 2]
        if (
            start != dict(i=i, state="started", **spec)
            or stop["state"] != "finished"
            or stop["i"] != i
            or len(stop["rows"]) != len(list(requests(spec)))
        ):
            raise ValueError("Unmatched bundle")
        for r, (offset, lane, _) in zip(stop["rows"], requests(spec), strict=True):
            if (r["offset_ms"], r["socket"]) != (offset, lane):
                raise ValueError("Changed dispatch")
            yield dict(i=i, **spec, **r)


def p95(values):
    return round(sorted(values)[math.ceil(0.95 * len(values)) - 1], 2) if values else None


def median(values):
    return round(statistics.median(values), 2) if values else None


def interval(pairs):
    groups = defaultdict(list)
    for r in pairs:
        groups[r["case"]].append(r["saved_ms"])
    if not groups:
        return None, None
    rng = random.Random(91731)
    data = list(groups.values())
    points = sorted(
        statistics.median(itertools.chain.from_iterable(rng.choices(data, k=len(data))))
        for _ in range(10000)
    )
    return round(points[249], 2), round(points[9749], 2)


def report(out, dest):
    data = list(validate(out))
    ledger = json.loads((out / "ledger.json").read_text())
    if set(ledger) != {"openai"}:
        raise ValueError("Changed provider")
    lines = []
    effects = []
    targets = [r for r in data if not r["offset_ms"]]
    for load in (1, 2, 0):
        subset = [r for r in targets if not load or r["load"] == load]
        groups = defaultdict(dict)
        for r in subset:
            groups[(r["case"], r["load"])][r["arm"]] = r
        for arm in ARMS:
            batch = [g[arm] for g in groups.values()]
            valid = [r for r in batch if not r["error"]]
            counts = Counter(r["active_here"] for r in batch)
            lines.append(
                dict(
                    load=load or "all",
                    arm=arm,
                    n=len(batch),
                    errors=len(batch) - len(valid),
                    unoccupied=counts[0],
                    one=counts[1],
                    two=counts[2],
                    **{
                        k + "_" + name: fn([r[k] for r in valid if r[k] is not None])
                        for k in ("slip_ms", "send_ms", "sent_to_first_ms", "unit_ms", "sent_to_last_ms")
                        for name, fn in (("median", median), ("p95", p95))
                    },
                )
            )
        comparisons = []
        for (case, level), g in sorted(groups.items()):
            shared, separate = g["shared"], g["separate"]
            if shared["error"] or separate["error"]:
                continue
            comparisons.append(
                dict(case=case, load=level, saved_ms=round(shared["unit_ms"] - separate["unit_ms"], 3))
            )
        lo, hi = interval(comparisons)
        values = [r["saved_ms"] for r in comparisons]
        effects.append(
            dict(
                load=load or "all",
                n=len(values),
                wins=sum(x > 0 for x in values),
                losses=sum(x < 0 for x in values),
                median_saved_ms=median(values),
                lower_ms=lo,
                upper_ms=hi,
            )
        )
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (dest / "sources.json").open("x") as f:
        durable(f, dict(plan=design(), log=sha(out / "log.jsonl"), ledger=ledger))
    for file, rows in (("requests", data), ("summary", lines), ("effects", effects)):
        sheet(dest / (file + ".csv"), rows)
    print(ledger, effects)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--paid", action="store_true")
    mode.add_argument("--report", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    if args.report:
        report(args.folder, args.report)
    else:
        asyncio.run(run(args.folder, args.paid))
