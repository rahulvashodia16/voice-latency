"""Paired interim recognition timing relative to nominal end, without transcripts."""

import argparse
import json
from pathlib import Path
from statistics import median

from bench.interim_stream import SETTINGS, digest, history, summarize
from bench.trial import sha


def difference(cases, key):
    """Pair only when both clocks exist. Keep all attempts in deadline counts."""
    arms = tuple(SETTINGS)
    observed = [[c[arm][key] if not c[arm]["error"] else None for arm in arms] for c in cases]
    delta = [b - a for a, b in observed if a is not None and b is not None]
    relative = {}
    for deadline in (-300, -200, -100, 0, 100, 200, 300, 500):

        def in_time(v, deadline=deadline):
            return v is not None and (v < deadline if not deadline else v <= deadline)

        table = [(in_time(a), in_time(b)) for a, b in observed]
        relative[deadline] = dict(
            flux=sum(a for a, _ in table),
            nova=sum(b for _, b in table),
            either=sum(a or b for a, b in table),
            both=sum(a and b for a, b in table),
        )
    return dict(
        pairs=len(delta),
        earlier_nova=sum(d < 0 for d in delta),
        earlier_flux=sum(d > 0 for d in delta),
        median_nova_minus_flux_ms=round(median(delta), 3) if delta else None,
        deadlines_ms=relative,
    )


def cleared(report):
    cases = report["turns"]
    rows = []
    for c in cases:
        row = {"index": c["index"]}
        for arm in SETTINGS:
            r = c[arm]
            row[arm] = {
                k: r[k]
                for k in (
                    "final_ms",
                    "edits",
                    "segments",
                    "early_pauses",
                    "reference_words",
                    "standalone_splits",
                    "first_reference_ms",
                    "first_flux_identity_ms",
                    "max_schedule_slip_ms",
                )
            }
            row[arm]["failed"] = bool(r["error"])
        rows.append(row)
    stats = {}
    for arm in SETTINGS:
        finals = [
            c[arm]["final_ms"] for c in cases if not c[arm]["error"] and c[arm]["final_ms"] is not None
        ]
        slip = [
            c[arm]["max_schedule_slip_ms"] for c in cases if c[arm]["max_schedule_slip_ms"] is not None
        ]
        stats[arm] = dict(
            median_final_ms=median(finals) if finals else None,
            over_40ms=sum(t > 40 for t in slip),
            max_slip_ms=max(slip, default=None),
        )
    return dict(
        plan=report["plan"],
        journal=report["records_sha256"],
        planned=report["planned"],
        attempted=report["attempted"],
        arms=report["arms"],
        delivery=stats,
        paired={
            k: difference(cases, k) for k in ("first_reference_ms", "first_flux_identity_ms", "final_ms")
        },
        turns=rows,
    )


def verify(manifest, run):
    plan = json.loads((run / "plan.json").read_text())
    turns = json.loads(manifest.read_text())["turns"]
    if (
        sha(manifest) != plan["manifest"]
        or len(turns) != len(plan["samples"])
        or any(
            sha(manifest.parent / t["file"]) != p["sha256"]
            for t, p in zip(turns, plan["samples"], strict=True)
        )
    ):
        raise ValueError("Changed inputs")
    signature = digest(plan)
    log = run / "records.jsonl"
    pairs = history(log, signature, len(turns))
    rebuilt = dict(plan=signature, records_sha256=sha(log), **summarize(turns, pairs))
    if len(pairs) != len(turns) or rebuilt != json.loads((run / "summary.json").read_text()):
        raise ValueError("Incomplete or inconsistent study")
    return cleared(rebuilt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    result = verify(args.manifest, args.run)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(result["attempted"], result["delivery"])
    for k, row in result["paired"].items():
        print(k, {x: y for x, y in row.items() if x != "deadlines_ms"}, row["deadlines_ms"][0])


if __name__ == "__main__":
    main()
