"""Verify and summarize matched calls, including setup failures and disputed grades.

No network. Provider amounts are local ledger changes over the scheduled call
windows, excluding the later independent transcriptions. They are not invoices.
"""

import argparse
import csv
import hashlib
import json
import math
import statistics
from collections import Counter
from itertools import combinations
from pathlib import Path

from bench.outcomes import adjudicate, paired, receipt_windows, rows, summary
from bench.seal import verify
from bench.trial import load_plan, sha

GRADES = ("opening", "complete", "safe")
FIELDS = ("success", "correct", "fast", "early", "robust", "original_success", "louder_success")
STRICT_FIELDS = ("central_success", "sdk_only_success", "louder_robust")


def duplicate_sample(units):
    """A fifth of the independent units, all arms and workers, chosen before collection."""

    def key(u):
        return hashlib.sha256(("voice-review-v1|" + u).encode()).digest()

    units = sorted(set(units), key=key)
    return set(units[: math.ceil(len(units) / 5)])


def read_reviews(path):
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames or []
        if not fields or len(set(fields)) != len(fields) or any(not k.strip() for k in fields):
            raise ValueError("Invalid review header")
        raw = list(reader)
        if any(None in row or None in row.values() for row in raw):
            raise ValueError("Wrong number of review fields")
    found = {r["uid"]: r for r in raw}
    if len(raw) != len(found):
        raise ValueError("Duplicate review ID")
    for r in found.values():
        if not r.get("recording") or not (r.get("note") or "").strip() or r.get("listened") != "yes":
            raise ValueError("Expected a complete listening review with reasons")
        if any(r.get(k) not in ("yes", "no") for k in GRADES):
            raise ValueError("Unfinished judgment")
    return found


def grades(items, reviews, second=None):
    expected = {r["uid"] for r in items if r["audited"]}
    if expected != reviews.keys() or len({r["uid"] for r in items}) != len(items):
        raise ValueError("Review does not cover the audited offers exactly")
    if any(r["recorded"] and not r["audited"] for r in items):
        raise ValueError("Missing independent transcription")
    units = duplicate_sample(r["unit"] for r in items)
    selected = {r["uid"] for r in items if r["audited"] and r["unit"] in units}
    if second is not None and selected != second.keys():
        raise ValueError("Second review does not cover the blinded subset")
    agreement = Counter()
    disputes = []
    results = []
    for row in items:
        uid = row["uid"]
        entry = reviews.get(uid, {}).copy()
        first = adjudicate(row, entry)
        if second is not None and uid in selected:
            other = second[uid]
            check = adjudicate(row, other)
            if entry["clip_sha256"] != other["clip_sha256"]:
                raise ValueError("Reviewers heard different files")
            diff = [k for k in GRADES if entry[k] != other[k]]
            agreement.update(diff)
            agreement["quality"] += int(first["quality"] != check["quality"])
            if diff:
                # A disagreement cannot manufacture a primary success. Preserve
                # the first review as a separate sensitivity analysis.
                disputes.append(dict(uid=uid, different=diff, first=entry["note"], second=other["note"]))
                entry.update({k: "no" for k in diff})
                entry["note"] += " / " + other["note"]
        result = adjudicate(row, entry)
        result.update(first_review_success=first["success"], first_review_correct=first["correct"])
        result.update({k: entry.get(k) == "yes" for k in GRADES})
        results.append(result)
    return results, dict(
        duplicate_units=sorted(units),
        duplicated=len(second or {}),
        disagreement=dict(agreement),
        disputes=disputes,
    )


def block_summary(group, costs=None):
    data = summary(group)
    data.update(
        {k: sum(r[k] for r in group) for k in (*GRADES, "first_review_success", "first_review_correct")}
    )
    data["failed_checks"] = dict(Counter(f for r in group for f in r["failures"]))
    if all(r.get("strict") for r in group):
        times = sorted(
            r["louder_ms"] for r in group if r["louder_ms"] is not None and r["louder_ms"] >= 0
        )
        data.update(
            louder_timed=len(times),
            louder_p50_ms=round(statistics.median(times), 3) if times else None,
            louder_p95_ms=times[math.ceil(0.95 * len(times)) - 1] if times else None,
        )
        for name in [
            *STRICT_FIELDS,
            "provider_finals",
            "sdk_finals",
            "continuations",
            "resumptions",
            "preview_unavailable",
            "draft_errors",
            "unverified_repeats",
            "admission_refusals",
            "cost_verified",
            "retries",
            "completed_usage",
            "authorized_generations",
            "dispatched_generations",
            "intent_generations",
        ]:
            data[name] = (
                sum(r.get(name) or 0 for r in group)
                if any(r.get(name) is not None for r in group)
                else None
            )
    data["draft_starts"] = sum(r.get("starts", 0) for r in group)
    data["submitted_units"] = sum(r.get("submitted", 0) for r in group)
    data["released_units"] = sum(r.get("released", 0) for r in group)
    data["prepared_before_trigger"] = sum(bool(r.get("ready_at_trigger")) for r in group)
    if costs is not None:
        total = sum(costs.values())
        hits = data["correct_in_time"]
        data.update(
            ledger_micros=costs,
            total_micros=total,
            per_offered_micros=round(total / len(group)),
            per_success_micros=round(total / hits) if hits else None,
        )
    return data


def no_higher_cost(baseline, candidate):
    """Compare total microdollars per timely success without display rounding."""
    if any(
        arm.get("total_micros") is None or not arm.get("correct_in_time")
        for arm in (baseline, candidate)
    ):
        return None
    return (
        candidate["total_micros"] * baseline["correct_in_time"]
        <= baseline["total_micros"] * candidate["correct_in_time"]
    )


def match(groups, costs):
    outcomes = {}
    methods = sorted(groups)
    for arm, group in groups.items():
        methods_present = {r["worker"] for r in group}
        outcomes[arm] = dict(
            all=block_summary(group, costs[arm]),
            by_worker={
                w: block_summary([r for r in group if r["worker"] == w]) for w in sorted(methods_present)
            },
        )
    pairs, worker_pairs, costs_per_success = {}, {}, {}
    strict = all(r.get("strict") for group in groups.values() for r in group)
    fields = (*FIELDS, *GRADES, "first_review_success", *(STRICT_FIELDS if strict else ()))
    for a, b in combinations(methods, 2):
        # Put the intervention last in the primary comparison.
        if b in ("text", "overlap", "confirmed") and a != "confirmed":
            a, b = b, a
        key = f"{a} to {b}"
        pairs[key] = {k: paired(groups[a], groups[b], field=k) for k in fields}
        worker_pairs[key] = {}
        for worker in outcomes[a]["by_worker"]:
            base, treatment = (
                [r for r in groups[arm] if r["worker"] == worker] for arm in (a, b)
            )
            worker_pairs[key][worker] = {
                k: paired(base, treatment, field=k) for k in ("success", "correct", *GRADES)
            }
        costs_per_success[key] = no_higher_cost(outcomes[a]["all"], outcomes[b]["all"])
    result = dict(arms=outcomes, contrasts=pairs, by_worker=worker_pairs,
                  no_higher_cost_per_success=costs_per_success)
    if {"text", "early", "private", "combined"} <= groups.keys():

        def share(arm):
            return sum(r["success"] for r in groups[arm]) / len(groups[arm])

        result["interaction"] = (share("combined") - share("early")) - (share("private") - share("text"))
    return result


def study(folder, manifest, primary, secondary=None, bounds=None, references=None):
    schedule = folder / "schedule.json"
    data = json.loads(schedule.read_text())
    verify(folder, data)
    events = [json.loads(line) for line in (folder / "blocks.jsonl").read_text().splitlines()]
    costs = receipt_windows(data["order"], events, sha(schedule))
    paths = {arm: folder / f"{folder.name}-{arm}" for arm in data["plans"]}
    expected = Counter((a, label) for a, plan in data["plans"].items() for label in plan["calls"])
    if Counter((e["arm"], e["label"]) for e in data["order"]) != expected:
        raise ValueError("Mismatched block plan")
    if data.get("independent"):
        from bench.seal import verify_evaluator
        from bench.study_guard import check_listeners

        verify_evaluator(folder)
        check_listeners(data, paths.values(), manifest, primary, secondary, bounds, references)
    items = []
    for arm, path in paths.items():
        frozen, _ = load_plan(path)
        if data["plans"][arm] != frozen:
            raise ValueError("Nested plan changed")
        subset = list(rows(path, manifest, bounds=bounds))
        if data.get("independent"):
            from bench.study_guard import enrich

            enrich(subset, path, manifest, events, arm, costs, frozen["settings"])
        for r in subset:
            r["arm"] = arm
        items.extend(subset)
    scored, agreement = grades(
        items, read_reviews(primary), read_reviews(secondary) if secondary else None
    )
    groups = {arm: [r for r in scored if r["arm"] == arm] for arm in paths}
    report = match(groups, costs)
    if data.get("independent"):
        report.update(
            independent=data["independent"],
            evidence=data["evidence"],
            binaries=data["binaries"],
            primary_schedule=data.get("primary_schedule"),
            global_ledger_windows=receipt_windows(data["order"], events, sha(schedule)),
        )
    report.update(
        agreement=agreement,
        schedule_sha256=sha(schedule),
        source_sha256=data["source_sha256"],
        ledger_windows=len(events),
        manifest_sha256=sha(manifest),
        primary_review=sha(primary),
        duplicate_review=sha(secondary) if secondary else None,
    )
    return report, scored


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for k in ("folder", "manifest", "primary", "destination"):
        cli.add_argument(k, type=Path)
    cli.add_argument("--secondary", type=Path)
    cli.add_argument("--bounds", type=Path)
    cli.add_argument("--references", type=Path)
    args = cli.parse_args()
    report, details = study(
        args.folder, args.manifest, args.primary, args.secondary, args.bounds, args.references
    )
    args.destination.mkdir(exist_ok=False, parents=True)
    for name, obj in (("summary", report), ("turns", details)):
        (args.destination / (name + ".json")).write_text(
            json.dumps(obj, indent=2, ensure_ascii=False) + "\n"
        )
    for arm, row in report["arms"].items():
        print(arm, json.dumps(row["all"]))


if __name__ == "__main__":
    main()
