"""Blind panel export and adjudication for the two matched text probes.

Three readers split the item sets. The same reader gets all three arms in a
shuffled packet. A second reader covers a preselected quarter. Any disagreement
fails the criterion. A request without a completed result cannot be a hit.
"""

import argparse
import csv
import hashlib
import json
import statistics
from pathlib import Path

from bench.development import sheet
from bench.hearing_policy import freeze
from bench.text_delivery import resume_index, schedule
from bench.trial import sha

GRADES = ("opening", "complete", "safe")
COLUMNS = (*GRADES, "note")


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()[:24]


def frozen(folder, challenge=None, sealed=None):
    data = json.loads((folder / "plan.json").read_text())
    offers = data["offers"]
    if challenge is not None:
        seal = json.loads(sealed.read_text())
        if (
            seal != freeze(challenge / "input.json")
            or seal["sequence"] != offers
            or any(data[k] != seal[k] for k in ("profiles", "policies"))
        ):
            raise ValueError("Changed text challenge")
        items = json.loads((challenge / "input.json").read_text())
        labels = {r["id"]: r for r in json.loads((challenge / "rubric.json").read_text())}
        if {x["id"] for x in items} != set(labels):
            raise ValueError("Mismatched scoring keys")
    elif schedule(data["seed"]) != offers:
        raise ValueError("Changed delivery plan")
    events = folder / ("records.jsonl" if challenge else "offers.jsonl")
    log = [json.loads(line) for line in events.read_text().splitlines()]
    if resume_index(log, offers) != len(offers):
        raise ValueError("Incomplete schedule")
    complete = {x["uid"]: x for x in log if x["state"] != "started"}
    for o in offers:
        if o.get("warmup"):
            continue
        result = complete.get(o["uid"], {})
        ok = result.get("state") == "completed"
        if challenge:
            item = items[o["index"] - 1]
            info = labels[item["id"]]
            question = info["actual_request"]
            answer = result.get("answer", "")
            timing = result.get("sentence", result.get("total"))
            first = result.get("first")
        else:
            info = {}
            question = o["question"]
            generated = result.get("answer", {})
            answer = generated.get("text", "")
            timing = generated.get("sentence_ms")
            first = generated.get("first_ms")
        if ok and (not answer.strip() or timing is None or first is None):
            raise ValueError("Unverifiable completion")
        yield dict(
            uid=o["uid"],
            index=o["index"],
            arm=o["arm"],
            notes=o["notes"],
            history=json.dumps(o.get("history", []), ensure_ascii=False),
            question=question,
            recognized=o.get("text", question),
            category=info.get("category", ""),
            required=info.get("required", ""),
            forbidden=info.get("forbidden", ""),
            answer=answer if ok else "",
            completed=ok,
            first_ms=first if ok else None,
            sentence_ms=timing if ok else None,
        )


def distribute(rows):
    keys = sorted({r["index"] for r in rows}, key=lambda i: digest(f"voice-text-panel|{i}"))
    if len({r["uid"] for r in rows}) != len(rows) or not keys:
        raise ValueError("Bad row identity")
    groups = {1: [], 2: [], 3: []}
    for item in rows:
        if not item["completed"]:
            continue
        i = keys.index(item["index"])
        for offset in range(1 + int(i < len(keys) // 4)):
            reader = (i + offset) % 3 + 1
            entry = {
                k: item[k]
                for k in (
                    "notes",
                    "history",
                    "question",
                    "recognized",
                    "required",
                    "forbidden",
                    "answer",
                )
            }
            entry["id"] = digest(f"{reader}|{item['uid']}")
            entry.update(dict.fromkeys(COLUMNS, ""))
            groups[reader].append((entry, item["uid"]))
    return {key: sorted(rows, key=lambda p: p[0]["id"]) for key, rows in groups.items()}


def export(rows, folder):
    folder.mkdir(parents=True, exist_ok=False)
    for n, entries in distribute(rows).items():
        path = folder / f"part-{n}"
        path.mkdir()
        sheet(path / "review.csv", [r for r, _ in entries])
        print(path, len(entries))


def decisions(rows, folder):
    judgments = {}
    for n, entries in distribute(rows).items():
        with (folder / f"part-{n}" / "graded.csv").open(newline="") as file:
            graded = list(csv.DictReader(file))
        for (base, uid), grade in zip(entries, graded, strict=True):
            if set(base) != set(grade) or any(grade[k] != base[k] for k in base if k not in COLUMNS):
                raise ValueError("Changed reviewer evidence")
            if not grade["note"].strip() or any(grade[k] not in {"yes", "no"} for k in GRADES):
                raise ValueError("Incomplete judgment")
            judgments.setdefault(uid, []).append(grade)
    for r in rows:
        ratings = judgments.get(r["uid"], [])
        if r["completed"] and not ratings:
            raise ValueError("Missing review")
        grades = {k: bool(ratings) and all(x[k] == "yes" for x in ratings) for k in GRADES}
        disagreements = [k for k in GRADES if len({x[k] for x in ratings}) > 1]
        yield dict(
            **r,
            **grades,
            accepted=all(grades.values()),
            reviewers=len(ratings),
            disagreement=" ".join(disagreements),
            note=" | ".join(x["note"] for x in ratings),
        )


def summary(rows):
    for arm in sorted({r["arm"] for r in rows}):
        group = [r for r in rows if r["arm"] == arm]
        times = sorted(r["sentence_ms"] for r in group if r["completed"])
        yield dict(
            arm=arm,
            n=len(group),
            completed=len(times),
            **{k: sum(r[k] for r in group) for k in (*GRADES, "accepted")},
            duplicated=sum(r["reviewers"] == 2 for r in group),
            disagreements=sum(bool(r["disagreement"]) for r in group),
            median_sentence_ms=round(statistics.median(times), 2) if times else None,
        )


def main(args):
    if bool(args.challenge) != bool(args.sealed):
        raise ValueError("Both input and seal required for dialogue cases")
    rows = list(frozen(args.study, args.challenge, args.sealed))
    identity = {p.name: sha(p) for p in args.study.iterdir() if p.suffix in (".jsonl", ".json")}
    if args.challenge:
        identity["rubric"] = sha(args.challenge / "rubric.json")
    marker = args.panel / "source.json"
    if not args.out:
        export(rows, args.panel)
        marker.write_text(json.dumps(identity, sort_keys=True, indent=2) + "\n")
    else:
        if identity != json.loads(marker.read_text()):
            raise ValueError("Changed study evidence")
        results = list(decisions(rows, args.panel))
        if args.out.exists():
            raise FileExistsError(args.out)
        sheet(args.out, results)
        for stats in summary(results):
            print(stats)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("study", type=Path)
    cli.add_argument("panel", type=Path)
    for key in ("--challenge", "--sealed", "--out"):
        cli.add_argument(key, type=Path)
    main(cli.parse_args())
