"""Replay recorded permit lifetimes against real local admission code.

No paid traffic. This is a fixed-arrival stress model. Rejecting an earlier
draft here cannot alter subsequent arrivals or create a new fallback. The
comparison concerns occupancy and admission, never predicted audio scores.
"""

import argparse
import csv
import json
import sqlite3
import tempfile
from contextlib import ExitStack, closing
from dataclasses import dataclass, replace
from pathlib import Path

from bench.trial import sha
from control.admission import LIMITS, Admission, Pressure


@dataclass(frozen=True)
class Request:
    start: float
    duration: float
    provider: str
    optional: bool
    certain: bool


def requests(events):
    started = {}
    first = None
    for e in events:
        if e["event"] == "permit_begin":
            if first is None:
                first = e["ns"]
            if e["permit"] in started:
                raise ValueError("Duplicate lease")
            started[e["permit"]] = e
        if e["event"] == "permit_end":
            item = started.pop(e["permit"])
            if item["provider"] != e["provider"] or e["ns"] < item["ns"]:
                raise ValueError("Unmatched permit")
            yield Request(
                (item["ns"] - first) / 1e9,
                (e["ns"] - item["ns"]) / 1e9,
                e["provider"],
                item["optional"],
                e["certain"],
            )
    if started or first is None:
        raise ValueError("Incomplete permit history")


class Recorder:
    def log(self, event, **kwargs):
        pass


def pressure(traces, concurrency, mode, guarded=True):
    if not traces or concurrency < 1 or mode not in ("recorded", "slow", "uncertain"):
        raise ValueError("Check work schedule")
    limits = LIMITS if guarded else {p: replace(v, reserve=0) for p, v in LIMITS.items()}
    events = []
    for i in range(concurrency):
        for j, req in enumerate(traces[i % len(traces)]):
            seconds = req.duration
            certain = req.certain
            if mode == "slow" and req.optional:
                seconds += 0.75
            if mode == "uncertain" and req.optional and j % 5 == 1:
                certain = False
            start = req.start
            events.append((start, 1, i, j, req))
            events.append((start + max(1e-6, seconds), 0, i, j, replace(req, certain=certain)))
    held = {}
    now = 0.0
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:

        def connection():
            db = stack.enter_context(closing(sqlite3.connect(Path(tmp) / "pressure.db")))
            return Admission(db, Recorder(), limits=limits, clock=lambda: now)

        agents = [connection() for _ in range(concurrency)]
        stats = {
            k: dict(
                offered_optional=0,
                offered_confirmed=0,
                refused_optional=0,
                refused_confirmed=0,
                max_active=0,
                max_recent=0,
            )
            for k in limits
        }
        for stamp, begin, i, j, req in sorted(events):
            now = stamp
            provider = req.provider
            row = stats[provider]
            limit = limits[provider]
            if not begin:
                permit = held.pop((i, j), None)
                if permit is not None:
                    permit.finish(certain=req.certain)
                continue
            kind = "optional" if req.optional else "confirmed"
            row["offered_" + kind] += 1
            try:
                held[i, j] = agents[i].request(provider, optional=req.optional)
            except Pressure:
                row["refused_" + kind] += 1
            snap = agents[i].snapshot(provider)
            if snap["active"] > limit.simultaneous or snap["recent"] > limit.per_second:
                raise AssertionError("Local envelope exceeded")
            for key in ("active", "recent"):
                row["max_" + key] = max(row["max_" + key], snap[key])
        if held:
            raise ValueError("Leaked replay permit")
        now += max(limit.cooldown for limit in limits.values()) + 1
        for name, row in stats.items():
            row["after_cooldown"] = agents[0].snapshot(name)["active"]
            if row["after_cooldown"]:
                raise AssertionError("Permit failed to drain")
    return [
        dict(mode=mode, workers=concurrency, reserved=guarded, provider=p, **v) for p, v in stats.items()
    ]


def run(args):
    traces = [list(requests(json.loads(f.read_text())["events"])) for f in args.traces]
    data = []
    for mode in ("recorded", "slow", "uncertain"):
        for concurrency in args.workers:
            for guarded in (True, False):
                data.extend(pressure(traces, concurrency, mode, guarded))
    args.out.mkdir(parents=True, exist_ok=False)
    with (args.out / "pressure.csv").open("x", newline="") as f:
        w = csv.DictWriter(f, fieldnames=data[0], lineterminator="\n")
        w.writeheader()
        w.writerows(data)
    (args.out / "sources.json").write_text(
        json.dumps([dict(name=f.name, sha256=sha(f)) for f in args.traces], indent=2) + "\n"
    )
    print(len(data), "provider conditions")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    cli.add_argument("traces", type=Path, nargs="+")
    cli.add_argument("--workers", type=int, nargs="+", default=[1, 2, 4, 8])
    run(cli.parse_args())
