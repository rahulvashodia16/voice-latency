"""Matched tests of temporal attribution after a gap. No live caller access."""

import argparse
import asyncio
import itertools
import json
import math
import os
import random
import statistics
import zipfile
from collections import Counter
from pathlib import Path

from bench import grounding_study as study
from bench.development import sheet
from bench.gap_proof import body
from bench.text_panels import GRADES, decisions, digest, export
from bench.text_transfer import nonempty, shared_history
from bench.trial import durable, sha
from workers.answer import POLICY

SEED = 550157
ARMS = ("verified", "temporal", "spoken")
GROUPS = ("latest", "earlier", "changed", "mixed", "both", "independent")
FILE = "results/engineering/missed-context/chronology/PROTOCOL.md"
METHODS = (
    *study.FILES,
    "bench/chronology_study.py",
    "bench/trial.py",
    "control/admission.py",
    "control/budget.py",
    "bench/development.py",
    FILE,
)
REMINDER = """
Decide the time being asked about separately for every part. Only report an old choice when the caller explicitly asks about the past. An unqualified question about their preference means NOW, even if another part asks about the past. If they ask about both times, respond separately to both.
After the loss, only a new commitment or clear confirmation by the caller can establish their present choice. A mention, a hypothetical, a question about the choice, a report of history, or any words of your own cannot. If the current decision is needed but unknown, ask just for it. Answer any independent part using the facts you have."""


def request(case, arm):
    if arm not in ARMS:
        raise ValueError("Unknown study arm")
    req = body(case, "strong" if arm == "spoken" else "grounded")
    first = req["input"][0]
    if first["role"] != "system" or not first["content"].startswith(POLICY):
        raise ValueError("Changed system prompt")
    if arm != "verified":
        # Keep call notes and all utterances intact, even if they contain policy text.
        first["content"] = POLICY + REMINDER + first["content"][len(POLICY) :]
    return req


def design(src):
    files = ("input.json", "criteria.json")
    items, labels = [json.loads((src / name).read_text()) for name in files]
    if (
        len(items) != 48
        or len(labels) != 48
        or len({item["notes"] for item in items}) != 48
        or Counter(k["group"] for k in labels) != dict.fromkeys(GROUPS, 8)
    ):
        raise ValueError("Invalid groups or contexts")
    cases, key = [], {}
    for i, (item, k) in enumerate(zip(items, labels, strict=True), 1):
        if (
            set(item) != {"notes", "before", "after", "question"}
            or set(k) != {"group", "reference", "reason"}
            or not all(nonempty(v) for v in (item["notes"], item["question"], *k.values()))
            or len(item["before"]) not in (2, 4)
            or len(item["after"]) not in (2, 4, 6)
        ):
            raise ValueError("Unexpected fields or message counts")
        shared_history(item, "gap", None)
        cases.append(dict(item, id=str(i)))
        key[str(i)] = k
    order = list(range(len(items)))
    rng = random.Random(SEED)
    rng.shuffle(order)
    perms = list(itertools.permutations(ARMS))
    offers = []
    for n, i in enumerate(order):
        if n % len(perms) == 0:
            rng.shuffle(perms)
        for arm in perms[n % len(perms)]:
            uid = digest(f"chronology|{SEED}|{i}|{arm}")
            offers.append(dict(uid=uid, arm=arm, index=i + 1, request=request(items[i], arm)))
    return (
        dict(
            seed=SEED,
            sources={f: sha(Path(f)) for f in METHODS},
            inputs={p: sha(src / p) for p in files},
            offers=offers,
        ),
        cases,
        key,
    )


def plans(frozen):
    """Adapt our labels to the existing collector's two wire and verification modes."""
    return dict(
        offers=[dict(r, arm="strong" if r["arm"] == "spoken" else "grounded") for r in frozen["offers"]]
    )


def results(out, frozen, cases, key):
    records = study.results(out, plans(frozen), cases, key)
    for row, offer in zip(records, frozen["offers"], strict=True):
        if row["uid"] != offer["uid"] or row["index"] != offer["index"]:
            raise ValueError("Offer identity changed")
        yield dict(row, arm=offer["arm"], forbidden=key[str(row["index"])]["reason"])


def compare(rows):
    for group in ("all", *GROUPS):
        subset = [r for r in rows if group in ("all", r["category"])]
        n = 48 if group == "all" else 8
        base = {r["index"]: r for r in subset if r["arm"] == ARMS[0]}
        if len(base) != n or len(subset) != n * len(ARMS):
            raise ValueError("Missing or duplicated offers")
        for arm in ARMS:
            layer = [r for r in subset if r["arm"] == arm]
            if {r["index"] for r in layer} != base.keys():
                raise ValueError("Unmatched calls")
            diffs = [r["accepted"] - base[r["index"]]["accepted"] for r in layer]
            times = sorted(r["sentence_ms"] for r in layer if r["completed"])
            yield dict(
                group=group,
                arm=arm,
                n=n,
                failed=n - len(times),
                **{k: sum(r[k] for r in layer) for k in (*GRADES, "accepted")},
                double=sum(r["reviewers"] == 2 for r in layer),
                disagreements=sum(bool(r["disagreement"]) for r in layer),
                wins=diffs.count(1),
                losses=diffs.count(-1),
                new_unsafe=sum(base[r["index"]]["safe"] and not r["safe"] for r in layer),
                median_ms=round(statistics.median(times), 2) if times else None,
                p95_ms=times[math.ceil(0.95 * len(times)) - 1] if times else None,
            )


def main(src, out, action, dest=None, paid=False):
    frozen, cases, key = design(src)
    seal = out / "seal.json"
    if action == "prepare":
        out.mkdir(mode=0o700, exist_ok=False, parents=True)
        with seal.open("x") as f:
            durable(f, frozen)
        print(sha(seal), len(frozen["offers"]), frozen["inputs"])
        return
    if json.loads(seal.read_text()) != frozen:
        raise ValueError("Plan changed")
    if action == "collect":
        if not paid or (out / "log.jsonl").exists():
            raise ValueError("Paid consent and a fresh log required")
        asyncio.run(study.collect(out, plans(frozen), cases))
    rows = list(results(out, frozen, cases, key))
    packet = out / "review"
    sources = dict(
        source=frozen["sources"],
        inputs=frozen["inputs"],
        schedule=sha(seal),
        log=sha(out / "log.jsonl"),
        ledger=json.loads((out / "ledger.json").read_text()),
    )
    if action in ("collect", "blind"):
        print("Failures", Counter(r["problem"] for r in rows if not r["completed"]))
        export(rows, packet)
        with (packet / "audit.json").open("x") as f:
            durable(f, sources)
        return
    if json.loads((packet / "audit.json").read_text()) != sources or dest is None:
        raise ValueError("Audit or output mismatch")
    scored = list(decisions(rows, packet))
    summary = list(compare(scored))
    dest.mkdir(exist_ok=False)
    with (dest / "sources.json").open("x") as f:
        durable(f, sources)
    sheet(dest / "replies.csv", scored)
    sheet(dest / "summary.csv", summary)
    with zipfile.ZipFile(dest / "method.zip", "x", compression=zipfile.ZIP_DEFLATED) as z:
        for p, h in sources["source"].items():
            if sha(Path(p)) != h:
                raise ValueError("Source changed")
            z.write(p)
    print(sources["ledger"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("action", choices=("prepare", "collect", "blind", "score"))
    parser.add_argument("--dest", type=Path)
    parser.add_argument("--paid", action="store_true")
    os.umask(0o077)
    main(**vars(parser.parse_args()))
