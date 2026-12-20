"""Where could faster speech help given unchanged recognition, draft and permission clocks?

Every valid observed timing stays in place. Estimates describe opportunity only.
"""

import argparse
import json
import math
import statistics
from pathlib import Path

from bench.development import sheet
from bench.path_analysis import trace
from bench.trial import sha


def opportunity(row, t):
    """Move only the wait from observed submission to first audible PCM.

    Count a timing opportunity only on an ordinary useful late response. Hold
    any excess after the last dependency fixed, including trigger dispatch.
    A conditional hold, unmatched submission or negative residual gets no gain.
    """
    reason = "eligible"
    if not row["correct"] or row["success"] or row.get("ms") is None or row["ms"] < 500:
        reason = "other outcome"
    elif t.get("held") or t.get("discarded"):
        reason = "held"
    elif any(t.get(k) is None for k in ("permission", "submission", "voice", "return_residual")):
        reason = "incomplete trace"
    elif t["return_residual"] < 0 or t["submission"] > t["voice"]:
        reason = "inconsistent clocks"
    out = dict(
        uid=row["uid"],
        run=row["run"],
        index=row["index"],
        arm=row["arm"],
        worker=row["worker"],
        correct=row["correct"],
        success=row["success"],
        caller_ms=row.get("ms"),
        reason=reason,
    )
    for k in ("permission", "submission", "voice", "voice_wait", "return_residual"):
        out[k] = t.get(k)
    for target in ("minus25", 200, 100, 40, 15, 0):
        gain = None
        if reason == "eligible":
            p, s, v = t["permission"], t["submission"], t["voice"]
            earliest = max(s, v - 25) if target == "minus25" else min(v, s + target)
            gain = max(p, v) - max(p, earliest)
        out[f"extra_{target}"] = int(gain is not None and 0 <= row["ms"] - gain < 500)
    return out


def details(folder, report):
    summary = json.loads((report / "summary.json").read_text())
    if (
        sha(folder / "schedule.json") != summary["schedule_sha256"]
        or sha(folder / "source.zip") != summary["source_sha256"]
    ):
        raise ValueError("Changed schedule")
    cache = {}
    for r in json.loads((report / "turns.json").read_text()):
        result = {}
        if r["recorded"]:
            log = folder / r["run"] / (r["label"] + ".json")
            if log not in cache:
                call = cache[log] = json.loads(log.read_text())
                if call["recording_sha256"] != r["recording"]:
                    raise ValueError("Changed recording identity")
            call = cache[log]
            if call["turns"][r["index"] - 1]["file"] != r["file"]:
                raise ValueError("Not a continuous study")
            result = trace(call, r["index"] - 1)
            if result["ms"] != r["ms"] or result["worker"] != r["worker"]:
                raise ValueError("Changed measurement")
        yield opportunity(r, result)


def counts(label, rows):
    sample = sorted(r["voice_wait"] for r in rows if r["reason"] == "eligible")
    return dict(
        group=label,
        offered=len(rows),
        correct=sum(r["correct"] for r in rows),
        received_in_time=sum(r["success"] for r in rows),
        comparable_late=len(sample),
        median_voice_ms=round(statistics.median(sample), 3) if sample else None,
        p95_voice_ms=sample[math.ceil(0.95 * len(sample)) - 1] if sample else None,
        **{k: sum(r[k] for r in rows) for k in rows[0] if k.startswith("extra_")},
    )


def main(args):
    records = []
    hashes = {}
    for report in args.studies:
        for file in (
            report / "summary.json",
            report / "turns.json",
            Path("bench/voice_headroom.py"),
            Path("bench/path_analysis.py"),
        ):
            hashes[str(file)] = sha(file)
        records.extend(details(args.runs / report.name, report))
    if len({r["uid"] for r in records}) != len(records):
        raise ValueError("Repeated record")
    groups = [("all", records)]
    for key in ("run", "arm", "worker"):
        for value in sorted({r[key] for r in records}):
            groups.append((value, [r for r in records if r[key] == value]))
    results = [counts(k, g) for k, g in groups]
    args.dest.mkdir(parents=True, exist_ok=False)
    sheet(args.dest / "details.csv", records)
    sheet(args.dest / "summary.csv", results)
    (args.dest / "sources.json").write_text(json.dumps(hashes, indent=2, sort_keys=True) + "\n")
    print(results[0])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("studies", type=Path, nargs="+")
    main(parser.parse_args())
