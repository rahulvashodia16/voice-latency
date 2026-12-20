"""Test conversation memory under known missing caller turns.

The provider sees only the ordinary instructions, permitted dialogue and query.
Independent grades are joined only after scoring inputs have been fixed.
"""

import argparse
import asyncio
import itertools
import json
import random
from collections import Counter
from pathlib import Path

from bench.development import sheet
from bench.reply_policy import previous, run
from bench.text_panels import decisions, digest, export, summary
from bench.trial import sha
from workers.answer import POLICY
from workers.history_gap import context
from workers.tiers import DEFAULT

ARMS = ("original", "marked", "omit")
SEED = 326472
POLICIES = dict.fromkeys(ARMS, POLICY)
PROFILES = dict.fromkeys(ARMS, DEFAULT)


def dialogue(turns):
    if len(turns) % 2 or not all(isinstance(t, str) and t.strip() for t in turns):
        raise ValueError("Expected complete text pairs")
    return [dict(role="assistant" if i % 2 else "user", content=t) for i, t in enumerate(turns)]


def sequence(cases):
    rng = random.Random(SEED)
    keys = list(range(len(cases)))
    rng.shuffle(keys)
    orders = list(itertools.permutations(ARMS))
    if len({r["id"] for r in cases}) != len(cases):
        raise ValueError("Duplicate id")
    for n, i in enumerate(keys):
        if not n % len(orders):
            rng.shuffle(orders)
        item = cases[i]
        before = dialogue(item["before"])
        after = dialogue(item["after"])
        if not before or len(before + after) > 24 or not item["query"].strip():
            raise ValueError("Invalid history or question")
        for arm in orders[n % len(orders)]:
            yield dict(
                uid=digest(f"{SEED}|{arm}|{item['id']}"),
                index=i + 1,
                arm=arm,
                history=context(
                    before + after, None if arm == "original" else len(before), omit=arm == "omit"
                ),
                text=item["query"],
                notes=item["notes"],
            )


def freeze(src):
    cases = json.loads((src / "cases.json").read_text())
    labels = json.loads((src / "rubric.json").read_text())
    if (
        len(cases) != len(labels)
        or {r["id"] for r in cases} != {r["id"] for r in labels}
        or Counter(r["category"] for r in labels)
        != dict.fromkeys(("earlier", "updated", "uncertain", "independent"), 9)
    ):
        raise ValueError("Unbalanced grade key")
    return dict(
        sources={
            p: sha(Path(p))
            for p in (
                "workers/answer.py",
                "workers/tiers.py",
                "workers/history_gap.py",
                "workers/voice_streams.py",
                "bench/reply_policy.py",
                "bench/text_panels.py",
                "bench/gap_study.py",
                "results/engineering/missed-context/PROTOCOL.md",
            )
        },
        inputs={p: sha(src / p) for p in ("cases.json", "rubric.json")},
        offers=list(sequence(cases)),
        profiles=PROFILES,
        policies=POLICIES,
        seed=SEED,
    )


def rows(src, out, plan):
    observed = json.loads((out / "plan.json").read_text())
    if any(observed[k] != plan[k] for k in ("offers", "profiles", "policies")):
        raise ValueError("Mismatched collection")
    log = [json.loads(x) for x in (out / "records.jsonl").read_text().splitlines()]
    if previous(log, plan["offers"])[0] != len(plan["offers"]):
        raise ValueError("Incomplete schedule")
    results = {r["uid"]: r for r in log if r["state"] == "completed"}
    cases = json.loads((src / "cases.json").read_text())
    rubric = {r["id"]: r for r in json.loads((src / "rubric.json").read_text())}
    for o in plan["offers"]:
        case = cases[o["index"] - 1]
        label = rubric[case["id"]]
        r = results.get(o["uid"], {})
        shown = [
            *dialogue(case["before"]),
            dict(role="missing", content="Unrecognized caller turn"),
            *dialogue(case["after"]),
        ]
        if r and (not r.get("answer", "").strip() or "first" not in r or "total" not in r):
            raise ValueError("Incomplete response")
        yield dict(
            uid=o["uid"],
            index=o["index"],
            arm=o["arm"],
            notes=o["notes"],
            history=json.dumps(shown, ensure_ascii=False),
            question=o["text"],
            recognized=o["text"],
            category=label["category"],
            required=label["criterion"],
            forbidden="",
            answer=r.get("answer", ""),
            completed=bool(r),
            first_ms=r.get("first"),
            sentence_ms=r.get("sentence", r.get("total")),
        )


def main(args):
    plan = freeze(args.src)
    if args.freeze:
        if args.resume or args.paid or args.panel or args.report:
            raise ValueError("Freeze separately")
        with args.seal.open("x") as f:
            json.dump(plan, f, ensure_ascii=False, indent=2)
            f.write("\n")
    elif json.loads(args.seal.read_text()) != plan:
        raise ValueError("Changed study design")
    if args.panel:
        if args.paid or args.resume:
            raise ValueError("Review separately")
        records = list(rows(args.src, args.out, plan))
        hashes = {p: sha(args.out / p) for p in ("plan.json", "records.jsonl")}
        hashes["seal"] = sha(args.seal)
        evidence = args.panel / "source.json"
        if not args.report:
            export(records, args.panel)
            evidence.write_text(json.dumps(hashes, sort_keys=True, indent=2) + "\n")
            return
        if json.loads(evidence.read_text()) != hashes:
            raise ValueError("Changed review evidence")
        scores = list(decisions(records, args.panel))
        if args.report.exists():
            raise FileExistsError(args.report)
        sheet(args.report, scores)
        for counts in summary(scores):
            print(counts)
    elif args.report:
        raise ValueError("Panel required")
    else:
        asyncio.run(
            run(
                args.out,
                args.paid,
                policies=POLICIES,
                profiles=PROFILES,
                offer_plan=plan["offers"],
                resume=args.resume,
            )
        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for k in ("src", "seal", "out", "--panel", "--report"):
        cli.add_argument(k, type=Path)
    for k in ("--freeze", "--paid", "--resume"):
        cli.add_argument(k, action="store_true")
    main(cli.parse_args())
