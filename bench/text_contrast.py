"""Pair blinded text grades. No simulation grants credit for speech or latency."""

import argparse
import csv
import json
import statistics
from collections import Counter
from itertools import product
from pathlib import Path

from bench.development import sheet
from bench.text_panels import GRADES
from bench.text_transfer import DESIGNS
from bench.trial import sha
from workers.answer import boundary, reversal_risk


def hold_range(answer):
    # The text client timed the first boundary but did not store delta boundaries.
    # Consider each possible split (and the unsplit fallback) before labeling a hold.
    if not answer:
        return None, None
    starts = [
        answer[:i].strip() for i, char in enumerate(answer, 1) if char in ".?!" and boundary(answer[:i])
    ]
    flags = [reversal_risk(s) for s in (*starts, answer)]
    return all(flags), any(flags)


def read(path, study):
    _, groups, arms, _ = DESIGNS[study]
    with path.open(newline="") as f:
        data = list(csv.DictReader(f))
    if (
        len(data) != len(arms) * len(groups) * 8
        or len({r["uid"] for r in data}) != len(data)
        or Counter((r["category"], r["arm"]) for r in data) != dict.fromkeys(product(groups, arms), 8)
    ):
        raise ValueError("Missing or unmatched records")
    for r in data:
        for key in ("completed", "accepted", *GRADES):
            r[key] = {"True": True, "False": False}[r[key]]
        if r["accepted"] != (r["completed"] and all(r[k] for k in GRADES)):
            raise ValueError("Inconsistent verdict")
        r["hold_min"], r["hold_max"] = hold_range(r["answer"])
    return data


def compare(data, study):
    _, groups, arms, _ = DESIGNS[study]
    baseline = "ordinary" if study == "concise" else "marked"
    for group, arm in product((*groups, "all"), arms):
        rows = [r for r in data if group in ("all", r["category"])]
        left = {r["index"]: r for r in rows if r["arm"] == baseline}
        right = {r["index"]: r for r in rows if r["arm"] == arm}
        if (
            len(left) != len(rows) // len(arms)
            or left.keys() != right.keys()
            or any(
                left[k][col] != right[k][col]
                for k in left
                for col in ("question", "notes", "history", "category", "required")
            )
        ):
            raise ValueError("Evidence mismatch")
        delta = [right[k]["accepted"] - left[k]["accepted"] for k in left]
        ready = [r for r in right.values() if r["completed"]]
        times = sorted(float(r["sentence_ms"]) for r in ready)
        yield dict(
            group=group,
            arm=arm,
            baseline=baseline,
            offers=len(right),
            completed=len(ready),
            **{col: sum(r[col] for r in right.values()) for col in ("accepted", *GRADES)},
            gains=delta.count(1),
            losses=delta.count(-1),
            ties=delta.count(0),
            safe_losses=sum(left[k]["safe"] and not right[k]["safe"] for k in left),
            double_review=sum(r["reviewers"] == "2" for r in ready),
            disagreement=sum(bool(r["disagreement"]) for r in ready),
            hold_min=sum(r["hold_min"] for r in ready),
            hold_max=sum(r["hold_max"] for r in ready),
            total_chars=sum(len(r["answer"]) for r in ready),
            sentence_median=round(statistics.median(times), 2) if times else None,
            sentence_p95=times[(95 * len(times) - 1) // 100] if times else None,
        )


def main(study, folder, dest):
    seal = json.loads((folder / "seal.json").read_text())
    if seal["study"] != study or any(sha(Path(p)) != h for p, h in seal["sources"].items()):
        raise ValueError("Source or study drift")
    costs = [json.loads(line) for line in (folder / "ledger.jsonl").read_text().splitlines()]
    if costs[-1]["state"] != "end":
        raise ValueError("Incomplete window")
    book = {k: costs[-1]["micros"][k] - v for k, v in costs[0]["micros"].items()}
    if book["deepgram"] or book["elevenlabs"] or book["openai"] < 0:
        raise ValueError("Unrelated provider work")
    path = dest / "transfer.csv"
    data = read(path, study)
    if [r["uid"] for r in data] != [r["uid"] for r in seal["offers"]]:
        raise ValueError("Order drift")
    overview = list(compare(data, study))
    src = {**seal["sources"], "bench/text_contrast.py": sha(Path(__file__))}
    manifest = dict(
        study=study,
        seed=seal["seed"],
        source=src,
        input=seal["inputs"],
        results=sha(path),
        plan=sha(folder / "seal.json"),
        records=sha(folder / "responses/records.jsonl"),
        estimate_micros=book,
    )
    with (dest / "transfer-source.json").open("x") as f:
        json.dump(manifest, f, indent=2)
        f.write("\n")
    sheet(dest / "transfer-summary.csv", overview)
    print(book)
    for row in overview:
        if row["group"] == "all":
            print(row)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("study", choices=tuple(DESIGNS))
    ap.add_argument("folder", type=Path)
    ap.add_argument("dest", type=Path)
    main(**vars(ap.parse_args()))
