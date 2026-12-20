"""Audit a saved local endpoint replay using just the standard library."""

import argparse
import csv
import hashlib
import json
import math
import re
from pathlib import Path
from statistics import mean

LEAD = 400
POLICIES = ("base", "defer", "smart")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def write_rows(path, rows):
    with path.open("x", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def read_rows(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def words(text):
    return re.findall(r"\w+(?:'\w+)*", text.casefold().replace("’", "'"))


def distance(a, b):
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev = row
        row = [i]
        for j, y in enumerate(b, 1):
            row.append(min(prev[j] + 1, row[-1] + 1, prev[j - 1] + (x != y)))
    return row[-1]


def ends(events, mark):
    return [(e["t"] - mark, e["text"]) for e in events if e["event"] == "end" and e["text"]]


def outcome(name, events, mark, ref):
    found = ends(events, mark)
    first = found[0][0] if found else ""
    final = found[-1][0] if found and found[-1][0] >= 0 else ""
    return {
        name + "_first_ms": first,
        name + "_final_ms": final,
        name + "_split": int(len(found) > 1),
        name + "_edits": distance(ref, words(" ".join(t for _, t in found))),
    }


def turn_row(info, streams, checks, guarded):
    ref = words(info["text"])
    mark = info["end"]
    row = dict(
        group=info["group"],
        clip=info["clip"],
        sha256=info["sha256"],
        mark_ms=mark - LEAD,
        words=len(ref),
        guarded_matches=int(all(guarded[k] == streams[k] for k in guarded)),
    )
    for name in POLICIES:
        row.update(outcome(name, streams[name], mark, ref))
    selected = [x for x in checks if x["eligible"] is not None]
    row.update(
        smart_checks=len(checks),
        smart_held=sum(x["p"] <= 0.5 for x in selected),
        smart_first_quiet_ms=selected[0]["q"] if selected else "",
        smart_first_p=round(selected[0]["p"], 6) if selected else "",
    )
    return row


def short_row(info, streams, scores):
    row = dict(
        group=info["group"],
        clip=info["clip"],
        sha256=info["sha256"],
        voice=info["voice"],
        rate=info["rate"],
        prompt=info["text"],
        mark_ms=info["end"] - LEAD,
    )
    for name in ("base", "blanket", "min3", "defer"):
        found = ends(streams[name], info["end"])
        row[name + "_first_ms"] = found[0][0] if found else ""
        if name != "base":
            row[name + "_changed"] = int(found != ends(streams["base"], info["end"]))
    for q in (160, 240, 400):
        row[f"p{q}"] = round(scores[q], 6)
    return row


def percentile(values, fraction):
    if not values:
        return None
    values = sorted(values)
    x = (len(values) - 1) * fraction
    a, b = math.floor(x), math.ceil(x)
    return round(values[a] + (x - a) * (values[b] - values[a]), 3)


def early(row, key):
    return row[key + "_first_ms"] != "" and int(row[key + "_first_ms"]) < 0


def summarize(rows, key):
    final = key + "_final_ms"
    ready = [int(r[final]) for r in rows if r[final] != ""]
    pairs = [
        (int(r["base_final_ms"]), int(r[final]))
        for r in rows
        if not early(r, "base") and r["base_final_ms"] != "" and r[final] != ""
    ]
    added = [y - x for x, y in pairs if y > x]
    return dict(
        clips=len(rows),
        early=sum(early(r, key) for r in rows),
        splits=sum(int(r[key + "_split"]) for r in rows),
        missing=len(rows) - len(ready),
        p50_ms=percentile(ready, 0.5),
        p95_ms=percentile(ready, 0.95),
        word_edits=sum(int(r[key + "_edits"]) for r in rows),
        words=sum(int(r["words"]) for r in rows),
        saved=sum(early(r, "base") and not early(r, key) and r[final] != "" for r in rows),
        new_early=sum(not early(r, "base") and early(r, key) for r in rows),
        ordinary_pairs=len(pairs),
        delayed=len(added),
        mean_when_delayed_ms=round(mean(added), 2) if added else None,
        newly_at_or_over_500_ms=sum(x < 500 <= y for x, y in pairs),
    )


def summarize_short(rows):
    return dict(
        clips=len(rows),
        decoded=sum(r["base_first_ms"] != "" for r in rows),
        changed={k: sum(int(r[k + "_changed"]) for r in rows) for k in ("blanket", "min3", "defer")},
        incomplete={q: sum(float(r[q]) <= 0.5 for r in rows) for q in ("p160", "p240", "p400")},
    )


def write_summary(folder):
    turns = read_rows(folder / "turns.csv")
    short = read_rows(folder / "short.csv")
    for rows in (turns, short):
        if len(rows) != len({r["clip"] for r in rows}) or not rows:
            raise ValueError("Missing or duplicate clips")
        if any(not re.fullmatch("[a-f0-9]{64}", r["sha256"]) for r in rows):
            raise ValueError("Invalid audio digest")
    subsets = {
        "all": turns,
        "public_and_requests": [r for r in turns if r["group"] in {"public", "requests"}],
    }
    for name in sorted({r["group"] for r in turns}):
        subsets[name] = [r for r in turns if r["group"] == name]
    report = dict(
        turns={name: {key: summarize(rows, key) for key in POLICIES} for name, rows in subsets.items()},
        guarded_matches=sum(int(r["guarded_matches"]) for r in turns),
        short={
            g: summarize_short([r for r in short if r["group"] == g]) for g in ("command", "negation")
        },
    )
    path = folder / "summary.json"
    if path.exists():
        if json.loads(path.read_text()) != report:
            raise ValueError("Stored summary differs from CSV observations")
    else:
        with path.open("x") as f:
            json.dump(report, f, indent=2, sort_keys=True)
            print(file=f)
    return report


def verify(folder):
    required = ("turns.csv", "short.csv", "summary.json", "inference.csv")
    expected = json.loads((folder / "digests.json").read_text())
    for name in required:
        if expected.get(name) != digest(folder / name):
            raise ValueError(f"Changed or missing {name}")
    turns = read_rows(folder / "turns.csv")
    times = read_rows(folder / "inference.csv")
    if sum(int(r["smart_checks"]) for r in turns) != len(times):
        raise ValueError("Model timing count differs from the candidate count")
    report = write_summary(folder)
    report["inference"] = {"n": len(times)}
    for col in ("cpu_ms", "wall_ms"):
        values = [float(row[col]) for row in times]
        if any(not math.isfinite(x) or x <= 0 for x in values):
            raise ValueError("Nonpositive or nonfinite model timing")
        report["inference"][col] = {"p50": percentile(values, 0.5), "p95": percentile(values, 0.95)}
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    args = cli.parse_args()
    report = verify(args.folder)
    print(
        json.dumps(
            dict(
                all=report["turns"]["all"],
                short=report["short"],
                guarded_matches=report["guarded_matches"],
                inference=report["inference"],
            ),
            indent=2,
        )
    )
