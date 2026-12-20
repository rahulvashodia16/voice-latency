"""Validate complete, matched field scores and estimate the empty-window policy.

Private source text and audio stay in the scoring directory. The paired table
contains only aggregate counts. The whole-file fallback is an offline upper
bound on availability, as a live second decode can miss its deadline.
"""

import argparse
import json
from pathlib import Path

from bench.development import sheet
from bench.trial import sha


def read(source):
    path = source / "trials.json"
    if sha(path) != json.loads((source / "report.lock.json").read_text())[path.name]:
        raise ValueError("Unsealed field results")
    obj = json.loads(path.read_text())
    groups = {}
    expected = None
    for name, rows in obj.items():
        indexed = {r["sha256"]: r for r in rows}
        if not rows or len(indexed) != len(rows):
            raise ValueError("Invalid or repeated source")
        identities = {k: (r["file"], r["reference"]) for k, r in indexed.items()}
        if expected is None:
            expected = identities
        if expected != identities:
            raise ValueError("Unmatched sources")
        groups[name] = indexed
    return groups


def compare(groups):
    for name, original in sorted(groups.items()):
        model, codec, level = name.split("/")
        if level != "d0":
            continue
        dither = groups[f"{model}/{codec}/d8"]
        for policy in ("always", "empty_only"):
            changed = {
                key
                for key, row in original.items()
                if policy == "always" or (row["empty"] and not row["failed"])
            }
            chosen = {k: dither[k] if k in changed else original[k] for k in original}
            for metric in ("amount", "quantity", "protected", "normalized_exact"):
                pairs = [(original[k][metric], alt[metric]) for k, alt in chosen.items()]
                yield dict(
                    model=model,
                    codec=codec,
                    policy=policy,
                    metric=metric,
                    n=len(pairs),
                    dithered=len(changed),
                    extra_decodes=len(changed) if policy == "empty_only" else 0,
                    baseline=sum(x for x, _ in pairs),
                    alternative=sum(y for _, y in pairs),
                    wins=pairs.count((False, True)),
                    losses=pairs.count((True, False)),
                    ties=sum(x == y for x, y in pairs),
                    empty=sum(x["empty"] for x in chosen.values()),
                )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    sheet(args.output, list(compare(read(args.source))))
