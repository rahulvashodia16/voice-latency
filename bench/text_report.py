"""Join a complete blinded text screen to the original request receipts and schedule."""

import argparse
import json
from pathlib import Path
from statistics import median

from bench.development import sheet
from bench.reply_policy import previous, schedule


def join(folder):
    plan = json.loads((folder / "plan.json").read_text())
    offers = plan["offers"]
    inputs = {}
    for offer in offers:
        scene = offer["notes"], offer["text"]
        if inputs.setdefault(offer["index"], scene) != scene:
            raise ValueError("Mismatched questions")
    if schedule(plan["policies"], inputs=[inputs[i] for i in sorted(inputs)]) != offers:
        raise ValueError("Unexpected schedule")
    records = [json.loads(line) for line in (folder / "records.jsonl").read_text().splitlines()]
    n, completed = previous(records, offers)
    if n != len(offers) or len(records) != 2 * n:
        raise ValueError("Missing request start or terminal receipt")
    blinded = json.loads((folder / "blind.json").read_text())
    if sorted(completed, key=lambda r: r["uid"]) != blinded:
        raise ValueError("Modified review packet")
    grades = json.loads((folder / "rated.json").read_text())
    if set(grades) != {r["uid"] for r in blinded}:
        raise ValueError("Missing or extraneous judgment")
    for offer, receipt in zip(offers, records[1::2], strict=True):
        uid = offer["uid"]
        grade = dict(opening=False, complete=False, reason="Failed request")
        if receipt["state"] == "completed":
            grade = grades[uid]
            if (
                set(grade) != {"opening", "complete", "reason"}
                or not grade["reason"]
                or any(type(grade[k]) is not bool for k in ("opening", "complete"))
            ):
                raise ValueError("Invalid judgment")
        yield {**offer, **receipt, **grade, "both": grade["opening"] and grade["complete"]}


def summary(rows):
    for arm in sorted({r["arm"] for r in rows}):
        trials = [r for r in rows if r["arm"] == arm]
        counts = {k: sum(r[k] for r in trials) for k in ("opening", "complete", "both")}
        ms = {
            k: median([r[k] for r in trials if r.get(k) is not None] or [None])
            for k in ("first", "sentence", "total")
        }
        yield dict(arm=arm, offers=len(trials), **counts, **ms)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    rows = list(join(args.folder))
    sheet(args.output, sorted(rows, key=lambda x: (x["index"], x["arm"])))
    for row in summary(rows):
        print(row)
