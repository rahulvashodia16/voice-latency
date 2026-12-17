"""Select configurations from the development set, without reading held-out results."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from bench.run import OUT, digest, save_json, trial_list
from bench.run import summarize as rescore
from bench.stats import group, summarize


def select(rows):
    report = {}
    winners = {}
    for (worker,), worker_rows in group(rows, "worker").items():
        candidates = {}
        risks = {}
        for (setting,), part in group(worker_rows, "condition").items():
            metrics = summarize(part)
            risks[setting] = {
                r["clip_id"]
                for r in part
                if r["category"] in {"pause", "correction"}
                and (r["early"] or r.get("duplicate") or r["status"] == "interrupted")
            }
            stale = [
                r["trial_id"]
                for r in part
                if r["category"] == "correction"
                and (
                    r["early"]
                    or r.get("answer_count", 0) > 1
                    or (
                        r.get("answer")
                        and not r["correct"]
                        and any(
                            d in r["answer"].lower()
                            for d in ("tuesday", "wednesday", "monday", "friday")
                        )
                    )
                )
            ]
            candidates[setting] = dict(metrics, stale=stale)
        for name, m in candidates.items():
            m["added_cutoffs"] = sorted(risks[name] - risks["A"])
            m["eligible"] = not (m["stale"] or m["added_cutoffs"]) and m["valid"] > 0
        safe = [name for name, m in candidates.items() if m["eligible"]]

        def rank(name, candidates=candidates):
            m = candidates[name]
            return (-m["pass_pct"], m["valid_p95"], m["tts_chars"], m["requests"], name)

        # If every option is unsafe, retain baseline for diagnosis, never endorse it.
        winners[worker] = min(safe, key=rank) if safe else "A"
        report[worker] = dict(candidates=candidates, eligible=bool(safe))
    return dict(conditions=winners, screening=report)


def freeze(source, target):
    scored = []
    for trial in trial_list("screen"):
        path = source / trial["trial_id"]
        result = rescore(path)
        if any(v != result.get(k) for k, v in trial.items() if k != "status"):
            raise ValueError(f"Schedule mismatch at {path.name}")
        scored.append(result)
    decision = select(scored)
    if target.exists():
        prior = json.loads(target.read_text())
        if prior["conditions"] != decision["conditions"]:
            raise ValueError("Selection changed. Preserve the existing frozen run.")
        return prior
    decision.update(
        created=datetime.now(timezone.utc).isoformat(),
        manifest=digest(source / "manifest.json"),
        rule=digest(Path(__file__)),
    )
    save_json(target, decision)
    return decision


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--source", type=Path, default=OUT / "screen")
    cli.add_argument("--out", type=Path, default=OUT / "freeze.json")
    args = cli.parse_args()
    print(freeze(args.source, args.out)["conditions"])
