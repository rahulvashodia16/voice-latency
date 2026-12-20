"""Separate timing and audible usefulness of new directives and questions."""

import argparse
import csv
import json
import statistics
from pathlib import Path

from bench.development import sheet
from bench.request_review import GROUPS, verified
from bench.trial import sha


def detail(rows, kind, group, worker):
    from collections import Counter

    r = Counter(row["timing"] for row in rows)
    gaps = [float(row["gap_ms"]) for row in rows if row["timing"] in {"early", "late", "under"}]
    return dict(
        kind=kind,
        group=group,
        worker=worker,
        offered=len(rows),
        under=r["under"],
        early=r["early"],
        late=r["late"],
        missing=r["missing"],
        uncertain=r["uncertain"],
        signed_median_ms=round(statistics.median(gaps), 3) if gaps else None,
        split=sum(int(row["segments"]) > 1 for row in rows),
        useful=sum(row["rating"] == "useful" for row in rows),
        useful_in_time=sum(row["useful_under_500"] == "True" for row in rows),
        model_requests=sum(int(row["requests"]) for row in rows),
        cancelled=sum(int(row["cancelled"]) for row in rows),
    )


def table(src, results, manifest):
    import tempfile

    with (results / "turns.csv").open(newline="") as f:
        rows = {i["recording"]: i for i in csv.DictReader(f) if i["group"] in GROUPS}
    sources = json.loads(manifest.read_text())["turns"]
    with tempfile.TemporaryDirectory() as tmp:
        seen = set()
        for _, path, digest, question in verified(src, Path(tmp)):
            row = rows[path.as_posix()]
            source = sources[int(path.stem.split("-")[1]) - 1]
            if (
                digest != sha(results / path)
                or question != row["question"]
                or question != source["text"]
            ):
                raise ValueError("Changed reviewed recording")
            row["kind"] = source["kind"]
            seen.add(path.as_posix())
    if seen != rows.keys() or len(rows) != 96:
        raise ValueError("Unmatched trials")
    for kind in ["all", "request", "question"]:
        for group in GROUPS:
            for worker in ["both", "livekit", "pipecat"]:
                batch = [
                    r
                    for r in rows.values()
                    if (kind == "all" or kind == r["kind"])
                    and r["group"] == group
                    and (worker == "both" or worker == r["worker"])
                ]
                yield detail(batch, kind, group, worker)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("src", type=Path)
    p.add_argument("results", type=Path)
    p.add_argument("manifest", type=Path)
    p.add_argument("dest", type=Path)
    a = p.parse_args()
    sheet(a.dest, list(table(a.src, a.results, a.manifest)))
