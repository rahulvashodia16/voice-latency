"""Run old and new ledgers against matched temporary databases without account data."""

import argparse
import ast
import csv
import hashlib
import math
import random
import sqlite3
import statistics
import tempfile
import time
import zipfile
from collections import Counter, defaultdict
from contextlib import ExitStack, closing
from pathlib import Path

BUNDLE = Path(__file__).resolve().parent.parent / "handoff/proof/changes.zip"
SOURCES = {
    "before": "5a271be419e8d3879c161fff5d6db3388a902ea0bb89d52f9ae78613413a2259",
    "after": "2127160fd14d9e49257658a78eceab154e6e1d96f8cbdeed59b51f8ecb66de9a",
}
# Only the distribution of fee counts is taken from the earlier meter.
SEED_ROWS = {"deepgram": 2500, "elevenlabs": 2810, "openai": 13045}


def load(which):
    path = which + "/control/budget.py"
    with zipfile.ZipFile(BUNDLE) as src:
        data = src.read(path)
    if hashlib.sha256(data).hexdigest() != SOURCES[which]:
        raise ValueError("Wrong class source")
    tree = ast.parse(data)
    assignment = next(
        n for n in tree.body if isinstance(n, ast.Assign) and n.targets[0].id == "CLOUD_LIMITS"
    )
    meter = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "CloudMeter")
    scope = {"sqlite3": sqlite3, "time": time}
    exec(compile(ast.Module(body=[assignment, meter], type_ignores=[]), path, "exec"), scope)
    return scope["CloudMeter"], scope["CLOUD_LIMITS"]


def prepare(tmp, stack):
    rng = random.Random(2380551)
    payments = list(Counter(SEED_ROWS).elements())
    rng.shuffle(payments)
    instances = {}
    for version in SOURCES:
        factory, limits = load(version)
        item = stack.enter_context(closing(factory(tmp / (version + ".sqlite"))))
        with item.db as db:
            db.executemany(
                "INSERT INTO fees VALUES (?, ?, ?, ?)",
                [(k, 1, "Synthetic reservation", float(i)) for i, k in enumerate(payments)],
            )
            for provider, cents in limits.items():
                if provider not in SEED_ROWS:
                    raise ValueError("Unknown provider")
                db.execute(f"""CREATE TRIGGER voice_budget_{provider} BEFORE INSERT ON fees
                    WHEN NEW.provider='{provider}' AND NEW.micros + (
                      SELECT COALESCE(SUM(micros),0) FROM fees WHERE provider='{provider}'
                    ) >= {cents * 10000}
                    BEGIN SELECT RAISE(ABORT, '{provider} spending limit'); END""")
        if item.total() != SEED_ROWS:
            raise ValueError("Seed mismatch")
        instances[version] = item
    return instances


def exercise(tmp):
    rows = []
    with ExitStack() as stack:
        stores = prepare(tmp, stack)
        authors = list(stores)
        expected = Counter(SEED_ROWS)
        rng = random.Random(356142)
        for rep in range(-4, 100):
            keys = list(SEED_ROWS)
            rng.shuffle(keys)
            for i, provider in enumerate(keys):
                flip = (rep % 4 in (1, 2)) != (list(SEED_ROWS).index(provider) == 1)
                for j, version in enumerate(authors[::-1] if flip else authors):
                    t0 = time.perf_counter_ns()
                    ident = stores[version].reserve(provider, 1, "Synthetic reservation")
                    duration = time.perf_counter_ns() - t0
                    if ident != expected.total() + 1:
                        raise ValueError("Wrong row")
                    if rep >= 0:
                        rows.append(dict(
                            sqlite=sqlite3.sqlite_version, block=rep + 1, position=i + 1, first=int(j == 0),
                            version=version, provider=provider, ns=duration,
                        ))
                expected[provider] += 1
        if not all(db.total() == expected for db in stores.values()):
            raise ValueError("Totals disagree")
    return rows


def display(rows):
    stats = defaultdict(list)
    for r in rows:
        stats[r["version"], r["provider"]].append(int(r["ns"]) / 1_000_000)
    for k, g in sorted(stats.items()):
        print(*k, len(g), round(statistics.median(g), 4), round(sorted(g)[math.ceil(0.95 * len(g)) - 1], 4))


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("path", type=Path)
    cli.add_argument("--read", action="store_true")
    opts = cli.parse_args()
    if opts.read:
        with opts.path.open(newline="") as f:
            display(list(csv.DictReader(f)))
    else:
        with tempfile.TemporaryDirectory() as temporary:
            measurements = exercise(Path(temporary))
        with opts.path.open("x", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=measurements[0].keys())
            writer.writeheader()
            writer.writerows(measurements)
        display(measurements)
