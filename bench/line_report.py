"""Compare simulated line conditions after the original replay has closed."""

import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import median

from bench.decoder_screen import ONES, TENS, spelling
from bench.development import sheet
from bench.line_recognition import MODES, schedule, waveforms
from bench.transcription import edits, words
from bench.trial import sha

# A conservative diagnostic separate from exact speech. Dropping a time unit
# can preserve a number sequence and still make a transcript wrong.
NUMBERS = set(ONES + TENS + ["hundred", "thousand", "half", "quarter"])


def numeric(seq):
    return tuple(x for x in seq if x in NUMBERS or x.isdigit())


# Lexical probes expose substitutions that preserve the digit sequence.
# Post hoc diagnostic, never a substitute for the complete transcript.
POLARITY = set(
    "no not never neither nor none without cancel stop wait hold rather instead actually meant sorry correction".split()
)
ACTION = set(
    "set get give send use replace remove keep buy cancel start stop change add subtract reduce move reserve delete confirm return order book switch write read go".split()
)
OPERATOR = set(
    "plus times multiplied divided over minus before after past to per zero percent dollars hours minutes seconds".split()
)


def important(seq):
    return tuple(
        w
        for w in seq
        if (
            w in POLARITY
            or w in ACTION
            or w in OPERATOR
            or w in NUMBERS
            or w.isdigit()
            or w.endswith("n't")
            or len(w) == 1
        )
    )


def score(turn, row):
    final = [e for e in row.get("events", []) if e["kind"] == "EndOfTurn"]
    heard = " ".join(e["text"] for e in final).strip()
    ref, got = spelling(turn["text"]), spelling(heard)
    ms = round(final[0]["ms"] - 320 - turn["end_ms"], 3) if len(final) == 1 else None
    ok = len(final) == 1 and bool(heard) and "failure" not in row
    return dict(
        heard=heard,
        words=len(ref),
        edits=edits(ref, got),
        raw_exact=ok and words(turn["text"]) == words(heard),
        exact=ok and ref == got,
        same_numbers=ok and numeric(ref) == numeric(got),
        same_critical_sequence=ok and important(ref) == important(got),
        split=len(final) > 1,
        missing=not heard,
        failed="failure" in row,
        early=ms is not None and ms < 0,
        endpoint_ms=ms,
        slip_ms=row.get("isolated_slip"),
    )


def read(source, out, labels_dir=None):
    plan = json.loads((out / "plan.json").read_text())
    if sha(source / "input.json") != plan["manifest"]:
        raise ValueError("Changed audio or transcript")
    inputs = dict(waveforms(source))
    regional_only = plan.get("regional_only", False)
    if type(regional_only) is not bool:
        raise ValueError("Invalid schedule mode")
    modes = MODES[:2] if regional_only else MODES
    order = list(schedule(inputs, plan["seed"], modes))
    if order != plan["order"]:
        raise ValueError("Changed order or signal")
    turns = {t["sha256"]: t for t in json.loads((source / "input.json").read_text())["turns"]}
    if labels_dir is not None:
        # The driver saw only the muted text fields. Require a one-to-one join
        # on file and waveform identity before consulting offline labels.
        labeled = json.loads((labels_dir / "input.json").read_text())["turns"]
        if (
            len(labeled) != len(turns)
            or any(t["text"] for t in turns.values())
            or {(t["file"], t["sha256"]) for t in labeled}
            != {(t["file"], t["sha256"]) for t in turns.values()}
            or not all(t["text"].strip() for t in labeled)
        ):
            raise ValueError("Mismatched offline references")
        turns = {t["sha256"]: t for t in labeled}
    families = (labels_dir or source) / "families.json"
    labels = {t["file"]: t for t in json.loads(families.read_text())}
    log = [json.loads(s) for s in (out / "records.jsonl").read_text().splitlines()]
    expected = [
        (s, r)
        for j in range(0, len(order), len(modes))
        for s in ("started", "terminal")
        for r in order[j : j + len(modes)]
    ]
    for (s, job), r in zip(expected, log, strict=True):
        if r["state"] != s or any(r[k] != v for k, v in job.items()):
            raise ValueError("Unexpected record")
        if s == "started":
            continue
        t = turns[r["uid"]]
        model = next((x["name"] for c in r["connections"] for x in c if "name" in x), None)
        yield dict(
            **labels[t["file"]],
            source_sha256=t["sha256"],
            region=r["region"],
            kind=r["kind"],
            model=model,
            reference=t["text"],
            **score(t, r),
        )


def summarize(rows):
    groups = defaultdict(list)
    for r in rows:
        for a in ("all", r["family"]):
            groups[a, r["region"], r["kind"]].append(r)
    for (a, c, k), ls in sorted(groups.items()):
        times = [r["endpoint_ms"] for r in ls if r["endpoint_ms"] is not None]
        slips = [r["slip_ms"] for r in ls if r["slip_ms"] is not None]
        yield dict(
            family=a,
            region=c,
            kind=k,
            n=len(ls),
            **{
                field: sum(r[field] for r in ls)
                for field in (
                    "words",
                    "edits",
                    "raw_exact",
                    "exact",
                    "same_numbers",
                    "same_critical_sequence",
                    "split",
                    "missing",
                    "failed",
                    "early",
                )
            },
            median_end=round(median(times), 3) if times else None,
            peak_slip=max(slips, default=None),
        )


def contrasts(rows):
    index = {(r["region"], r["kind"], r["file"]): r for r in rows}
    if len(index) != len(rows):
        raise ValueError("Duplicate recognition")
    for area, kind in [("in", "wide"), ("in", "dither"), ("global", "phone")]:
        for metric in ("exact", "same_numbers", "same_critical_sequence"):
            pairs = [
                (index[("in", "phone", r["file"])][metric], r[metric])
                for r in rows
                if r["region"] == area and r["kind"] == kind
            ]
            if not pairs:
                continue
            yield dict(
                reference="in phone",
                alternative=area + " " + kind,
                metric=metric,
                paired=len(pairs),
                wins=pairs.count((False, True)),
                losses=pairs.count((True, False)),
                ties=sum(a == b for a, b in pairs),
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("run", type=Path)
    p.add_argument("report", type=Path)
    p.add_argument("--labels-dir", type=Path)
    a = p.parse_args()
    rows = list(read(a.source, a.run, a.labels_dir))
    totals = list(summarize(rows))
    pairs = list(contrasts(rows))
    a.report.mkdir(parents=True, exist_ok=True)
    sheet(a.report / "trials.csv", rows)
    sheet(a.report / "summary.csv", totals)
    sheet(a.report / "contrasts.csv", pairs)
    for t in totals:
        if t["family"] == "all":
            print(t)
