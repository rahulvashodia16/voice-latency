"""Balanced fresh text-only checks for missed turns and concise speech."""

import argparse
import asyncio
import itertools
import json
import random
from collections import Counter
from pathlib import Path

from bench.development import sheet
from bench.quoted_history import archive_context
from bench.reply_policy import previous, run
from bench.text_panels import decisions, digest, export, summary
from bench.trial import sha
from workers.answer import POLICY
from workers.history_gap import GAP
from workers.tiers import DEFAULT

SCOPE = (
    "One caller turn was lost here. The call notes still apply. Earlier caller choices are "
    "historical and might have changed. Trust the caller's later statements, including any "
    "update in the question you are answering now. Answer every known part directly. "
    "If a current choice is essential and is still unknown, ask specifically for that choice. "
    "Do not guess, ask them to repeat known details, or discuss the interruption."
)
MARKERS = {"original": None, "marked": GAP, "scoped": SCOPE}
GROUPS = ("missing", "historical", "immediate", "later", "notes", "mixed")
CONCISE = (
    POLICY
    + "\nFor a single clear question that asks only for a value, amount, name or time, a short spoken phrase with the right unit or referent is a complete answer. Omit unsolicited derivations, repeated quantities and restatements. Still explain when asked, answer each part, preserve decisive conditions in the opening and say when information is missing. A permission, obligation or policy requires a clear ruling with any applicable limit or exception, not just a number."
)
COMPACT_GROUPS = ("calculation", "fact", "correction", "policy", "unknown", "multipart")
DESIGNS = {
    "archive": (170489, GROUPS, {"marked": POLICY, "archive": POLICY}, "missed-context/ARCHIVE.md"),
    "gap": (896561, GROUPS, dict.fromkeys(MARKERS, POLICY), "missed-context/TRANSFER.md"),
    "concise": (497836, COMPACT_GROUPS, {"ordinary": POLICY, "concise": CONCISE}, "concise/PROTOCOL.md"),
}
SOURCES = (
    "bench/text_transfer.py",
    "bench/quoted_history.py",
    "bench/reply_policy.py",
    "bench/text_panels.py",
    "workers/answer.py",
    "workers/history_gap.py",
    "workers/tiers.py",
    "workers/voice_streams.py",
    "workers/voice_input.py",
)


def nonempty(text):
    return isinstance(text, str) and bool(text.strip())


def check_dialogue(turns):
    if not isinstance(turns, list) or len(turns) % 2:
        raise ValueError("Expected an even number of messages")
    for i, message in enumerate(turns):
        if (
            set(message) != {"role", "content"}
            or message["role"] != ("assistant" if i % 2 else "user")
            or not nonempty(message["content"])
        ):
            raise ValueError("Invalid dialogue")


def shared_history(case, study, arm):
    if study == "concise":
        check_dialogue(case["history"])
        if len(case["history"]) > 24:
            raise ValueError("History outside call window")
        return case["history"]
    for parts in (case["before"], case["after"]):
        check_dialogue(parts)
    if not case["before"] or len(case["before"] + case["after"]) > 24:
        raise ValueError("History outside call window")
    if study == "archive" and arm == "archive":
        return archive_context(case["before"] + case["after"], len(case["before"]))
    if arm is None:
        gap = [dict(role="missing", content="Unrecognized caller turn")]
    else:
        marker = MARKERS[arm]
        gap = [dict(role="system", content=marker)] if marker else []
    return case["before"] + gap + case["after"]


def sequence(cases, study="gap"):
    seed, _, policies, _ = DESIGNS[study]
    ids = set()
    rng = random.Random(seed)
    order = list(range(len(cases)))
    rng.shuffle(order)
    plans = list(itertools.permutations(policies))
    for n, i in enumerate(order):
        if not n % len(plans):
            rng.shuffle(plans)
        c = cases[i]
        shape = {"before", "after"} if study != "concise" else {"history"}
        if (
            set(c) != {"id", "notes", "question", *shape}
            or not nonempty(c["id"])
            or c["id"] in ids
            or not isinstance(c["notes"], str)
            or not nonempty(c["question"])
            or (study != "concise" and not nonempty(c["notes"]))
        ):
            raise ValueError("Bad case or identifier")
        ids.add(c["id"])
        for arm in plans[n % len(plans)]:
            yield dict(
                uid=digest(f"{seed}|{arm}|{c['id']}"),
                index=i + 1,
                arm=arm,
                history=shared_history(c, study, arm),
                notes=c["notes"],
                text=c["question"],
            )


def plan(src, study="gap"):
    seed, groups, policies, protocol = DESIGNS[study]
    sources = (*SOURCES, "results/engineering/" + protocol)
    inputs = {f: sha(src / f) for f in ("input.json", "rubric.json")}
    cases, rubric = [json.loads((src / p).read_text()) for p in inputs]
    if (
        len(cases) != len(rubric)
        or {c["id"] for c in cases} != {r["id"] for r in rubric}
        or Counter(r["group"] for r in rubric) != dict.fromkeys(groups, 8)
        or not all(nonempty(r["reference"]) for r in rubric)
    ):
        raise ValueError("Invalid rubric")
    return dict(
        study=study,
        seed=seed,
        inputs=inputs,
        sources={f: sha(Path(f)) for f in sources},
        offers=list(sequence(cases, study)),
        policies=policies,
        profiles=dict.fromkeys(policies, DEFAULT),
    )


def observed(src, out, frozen):
    saved = json.loads((out / "plan.json").read_text())
    expect = {k: frozen[k] for k in ("offers", "policies", "profiles")}
    if saved != dict(**expect, answer_sha256=frozen["sources"]["workers/answer.py"]):
        raise ValueError("Changed collection")
    log = [json.loads(line) for line in (out / "records.jsonl").read_text().splitlines()]
    if previous(log, frozen["offers"])[0] != len(frozen["offers"]):
        raise ValueError("Incomplete collection")
    results = {r["uid"]: r for r in log if r["state"] == "completed"}
    cases = json.loads((src / "input.json").read_text())
    labels = {r["id"]: r for r in json.loads((src / "rubric.json").read_text())}
    for offer in frozen["offers"]:
        case = cases[offer["index"] - 1]
        rubric = labels[case["id"]]
        shown = shared_history(case, frozen["study"], None)
        r = results.get(offer["uid"], {})
        if r and (not nonempty(r["answer"]) or "first" not in r or "total" not in r):
            raise ValueError("Incomplete reply")
        yield dict(
            uid=offer["uid"],
            index=offer["index"],
            arm=offer["arm"],
            notes=offer["notes"],
            history=json.dumps(shown, ensure_ascii=False),
            question=case["question"],
            recognized=offer["text"],
            category=rubric["group"],
            required=rubric["reference"],
            forbidden="",
            answer=r.get("answer", ""),
            completed=bool(r),
            first_ms=r.get("first"),
            sentence_ms=r.get("sentence", r.get("total")),
        )


def main(args):
    src, out = args.src, args.folder
    seal = out / "seal.json"
    responses = out / "responses"
    packet = out / "review"
    frozen = plan(src, args.study)
    if args.action == "plan":
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
        seal.write_text(json.dumps(frozen, indent=2, ensure_ascii=False) + "\n")
        print(len(frozen["offers"]), sha(seal), frozen["inputs"])
        return
    if json.loads(seal.read_text()) != frozen:
        raise ValueError("Changed design")
    if args.action == "collect":
        asyncio.run(
            run(
                responses,
                args.paid,
                policies=frozen["policies"],
                profiles=frozen["profiles"],
                offer_plan=frozen["offers"],
                resume=args.resume,
            )
        )
        return
    rows = list(observed(src, responses, frozen))
    audit = packet / "source.json"
    hashes = {f: sha(responses / f) for f in ("plan.json", "records.jsonl")}
    hashes["seal"] = sha(seal)
    if args.action == "blind":
        export(rows, packet)
        audit.write_text(json.dumps(hashes, indent=2) + "\n")
        return
    if hashes != json.loads(audit.read_text()) or args.report is None or args.report.exists():
        raise ValueError("Changed evidence or invalid output")
    scored = list(decisions(rows, packet))
    sheet(args.report, scored)
    for row in summary(scored):
        print(row)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("study", choices=tuple(DESIGNS))
    ap.add_argument("action", choices=("plan", "collect", "blind", "score"))
    ap.add_argument("src", type=Path)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--paid", action="store_true")
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()
    if (args.paid or args.resume) and args.action != "collect":
        ap.error("Paid operations require collect")
    main(args)
