"""Compare shadow flags on frozen, paired local ASR windows.

A joint trigger is scored separately against each available model to avoid
choosing a transcript by its reference. Never sum groups across models.
"""

import argparse
import json
from collections import defaultdict
from pathlib import Path

from bench.protected_alignment import screen


def trials(lines, window, level, labels=None):
    from bench.protected_report import _score, _scores, assess, paired

    pairs = defaultdict(dict)
    for line, sample in paired(lines, window, level, labels):
        key = line["uid"], line["kind"], line["region"]
        if sample["model"] in pairs[key]:
            raise ValueError("Duplicate model for one window")
        pairs[key][sample["model"]] = line, sample
    for group in pairs.values():
        if len(group) != 2:
            raise ValueError("Expected two distinct local models")
        line = next(iter(group.values()))[0]
        samples = [group[k][1] for k in sorted(group)]
        final = [e for e in line["events"] if e["kind"] == "EndOfTurn"]
        valid = len(final) == 1 and "failure" not in line and bool(final[0]["text"].strip())
        text = final[0]["text"] if valid else ""
        scores = _scores(final[0]) if valid else ()
        local = [s["text"] if "error" not in s else "" for s in samples]
        flags = screen(text, *local, scores, complete=valid)
        # Existing labels remain unchanged and are only consulted after screening.
        labels = [assess(line, s) for s in samples]
        for single, label, sample in zip(flags.single, labels, samples, strict=True):
            critical = _score(sample["reference"])[2]
            yield dict(
                turn=label["turn"],
                region=label["region"],
                codec=label["codec"],
                model=label["model"],
                valid=label["valid_primary"],
                available=label["local_available"],
                paired=all(r["local_available"] for r in labels),
                primary_exact=label["primary_exact"],
                critical_error=label["critical_error"],
                opportunity=label["opportunity"],
                local_critical_error=_score(sample["text"])[2] != critical,
                both_exact=all(r["local_exact"] for r in labels),
                either_exact=any(r["local_exact"] for r in labels),
                frozen=bool(label["kind"]),
                aligned=single,
                whole=flags.whole,
                shared=flags.shared,
                shared_low=flags.shared_low,
            )


def summarize(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r["region"], r["codec"], r["model"]].append(r)
    for (region, codec, model), group in sorted(groups.items()):
        for policy in ("frozen", "aligned", "whole", "shared", "shared_low"):
            flags = [r for r in group if r[policy]]
            new = [r for r in flags if not r["frozen"]]
            lost = [r for r in group if r["frozen"] and not r[policy]]
            errors = [r for r in flags if r["critical_error"]]
            alarms = [r for r in flags if not r["critical_error"]]
            yield dict(
                region=region,
                codec=codec,
                model=model,
                policy=policy,
                n=len(group),
                invalid=sum(not r["valid"] for r in group),
                missing_pair=sum(not r["paired"] for r in group),
                critical_errors=sum(r["critical_error"] for r in group),
                opportunities=sum(r["opportunity"] for r in group),
                flags=len(flags),
                confirmed=sum(r["opportunity"] for r in errors),
                unverified=sum(not r["opportunity"] for r in errors),
                false_alarms=len(alarms),
                exact_false_alarms=sum(r["primary_exact"] for r in alarms),
                both_exact_error_flags=sum(r["both_exact"] for r in errors),
                either_exact_error_flags=sum(r["either_exact"] for r in errors),
                gained_captures=sum(r["opportunity"] for r in new),
                lost_captures=sum(r["opportunity"] for r in lost),
                added_alarms=sum(not r["critical_error"] for r in new),
                removed_alarms=sum(not r["critical_error"] for r in lost),
                # Descriptive only. No transcript is ever changed.
                alternate_fixes_critical=sum(not r["local_critical_error"] for r in errors),
                alternate_breaks_critical=sum(r["local_critical_error"] for r in alarms),
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("lines", type=Path)
    p.add_argument("window", type=Path)
    p.add_argument("--local-dither", type=int, choices=(0, 8), default=0)
    p.add_argument("--detail", type=Path)
    p.add_argument("--labels", type=Path)
    args = p.parse_args()
    rows = list(trials(args.lines, args.window, args.local_dither, args.labels))
    if args.detail:
        with args.detail.open("x") as out:
            for r in rows:
                print(json.dumps(r), file=out)
    summary = dict(
        scope="offline_full_window", local_dither=args.local_dither, groups=list(summarize(rows))
    )
    print(json.dumps(summary, indent=2))
