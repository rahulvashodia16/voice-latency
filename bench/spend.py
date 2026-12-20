"""Reproduce the project's ledger estimate without provider keys or private receipts.

A row is a reservation, which can cover more than one minute, a canceled
request or part of one call. OpenAI usage can replace a reservation in place.
Fees are denominated in integer millionths of one US dollar. Never export
the detail field, which can be arbitrary receipt text.
"""

import argparse
import csv
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from control.budget import CLOUD_LIMITS


def category(provider, label):
    if provider == "deepgram":
        if label == "nova-3-audit":
            return "return audio audit"
        if label in {
            "flux field check",
            "flux recognition screen",
            "flux interim screen",
            "nova interim screen",
        }:
            return "recognition screens"
        if label.endswith(" minute") or label == "flux-minute":
            return "streaming recognition"
    if provider == "elevenlabs":
        if label == "scribe_v3 return audit":
            return "return audio audit"
        if label.startswith("eleven_"):
            return "voice synthesis"
        if label == "scribe recognition screen":
            return "recognition screens"
    if provider == "openai":
        if label.endswith(" live audio"):
            return "full-duplex voice"
        if label.endswith(" speech"):
            return "voice synthesis"
        if "transcribe" in label:
            return "recognition"
        if label.endswith((" default", " fast", " ultrafast", " text")):
            return "text generation"
        if label.endswith(" pilot") or label == "realtime-caller":
            return "real-time pilot"
    return "other"


def timestamp(date):
    if date.tzinfo is None or date.utcoffset() is None:
        raise ValueError("Specify timezone")
    return date.timestamp()


def aggregate(path, since, until):
    begin, end = timestamp(since), timestamp(until)
    if begin >= end:
        raise ValueError("Empty interval")
    count, micros = Counter(), Counter()
    with closing(sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(
            "SELECT provider, detail, micros FROM fees WHERE stamp>=? AND stamp<?", (begin, end)
        )
        for provider, label, amount in rows:
            if provider not in CLOUD_LIMITS or type(amount) is not int or amount <= 0:
                raise ValueError("Invalid ledger row")
            key = provider, category(provider, label)
            count[key] += 1
            micros[key] += amount
    return [
        dict(
            from_utc=since.astimezone(timezone.utc).isoformat(),
            until_utc_exclusive=until.astimezone(timezone.utc).isoformat(),
            provider=p,
            activity=a,
            fee_rows=count[p, a],
            estimated_micros=micros[p, a],
            estimated_usd=str(Decimal(micros[p, a]).scaleb(-6)),
        )
        for p, a in sorted(count)
    ]


def write(path, rows):
    if not rows:
        raise ValueError("No reservations in range")
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--ledger", type=Path, default=Path(".local/rush/caps.sqlite"))
    parser.add_argument("--since", type=datetime.fromisoformat, required=True)
    parser.add_argument("--until", type=datetime.fromisoformat, default=datetime.now(timezone.utc))
    args = parser.parse_args()
    if args.out.resolve() == args.ledger.resolve():
        parser.error("Choose a separate output")
    rows = aggregate(args.ledger, args.since, args.until)
    write(args.out, rows)
    totals = Counter()
    for row in rows:
        totals[row["provider"]] += row["estimated_micros"]
    for provider, value in sorted(totals.items()):
        print(provider, Decimal(value).scaleb(-6))
    print("estimated total", Decimal(sum(totals.values())).scaleb(-6))
