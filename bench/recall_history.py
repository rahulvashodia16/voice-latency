"""Matched follow-ups after intervening dialogue and a single earlier uncertain word.

Use the speech worker's exact input roles, with no target metadata in messages.
The caller input and the independent reader key are different files.
"""

import argparse
import asyncio
import hashlib
import itertools
import json
import math
import random
import re
import zipfile
from collections import Counter
from pathlib import Path

from bench import text_panels
from bench.development import sheet
from bench.hearing_policy import encode
from bench.reply_policy import previous, run
from bench.trial import sha
from workers.answer import POLICY
from workers.tiers import DEFAULT
from workers.turn_policy import identity

RECALL = """
For follow-ups, look back to what the caller said, even across unrelated exchanges. When an earlier word has two possible hearings, read the whole sentence each way. Use the situation, notes and later caller statements to decide which readings still fit. Carry a clearly supported choice forward until the caller changes it. Neither an earlier assistant reply nor silence proves a choice. If plausible readings remain, give their shared answer or ask one question to distinguish them when the answer would differ. Do not list alternatives when the evidence already settles it."""
POLICIES = {"ordinary": POLICY, "recall": POLICY + RECALL, "recall_sol": POLICY + RECALL}
PROFILES = {"ordinary": DEFAULT, "recall": DEFAULT, "recall_sol": "sol-fast"}
GROUPS = ("resolved", "literal", "ambiguous", "superseded", "wrong_reply", "clean")
SEED = 241337
DOC = Path("results/engineering/memory/PROTOCOL.md")
METHOD = [
    *(
        Path("bench", key + ".py")
        for key in (
            "recall_history",
            "text_panels",
            "reply_policy",
            "hearing_policy",
            "development",
            "trial",
        )
    ),
    *(Path("workers", key + ".py") for key in ("answer", "voice_streams", "turn_policy", "tiers")),
    Path("control/budget.py"),
    DOC,
]


def check(item, keys):
    if set(item) != set(keys) or not all(isinstance(value, str) for value in item.values()):
        raise ValueError("Unexpected item fields")


def messages(item):
    if (
        set(item) != {"notes", "history", "question"}
        or not isinstance(item["history"], list)
        or len(item["history"]) != 3
    ):
        raise ValueError("Incomplete conversation")
    for name in ("notes", "question"):
        if not isinstance(item[name], str) or not 0 < len(item[name].strip()) <= 350:
            raise ValueError("Unexpected study question or notes")
    used = 0
    history = []
    for record in item["history"]:
        check(record, ("caller", "assistant", "word", "alternate"))
        raw, reply, x, y = (record[k] for k in ("caller", "assistant", "word", "alternate"))
        if not raw.strip() or not reply.strip() or max(len(raw), len(reply)) > 600:
            raise ValueError("Invalid message")
        if x or y:
            seq = list(re.finditer(r"\b[^\W\d_]+\b", raw))
            slots = [i for i, v in enumerate(seq) if v.group() == x]
            if (
                len(slots) != 1
                or slots[0] in (0, len(seq) - 1)
                or not all(w.isalpha() and len(w) >= 4 for w in (x, y))
                or x.casefold() == y.casefold()
            ):
                raise ValueError("Expected one internal alternative")
            content = encode(dict(text=raw, uncertain_word=x, other_hearing=y))
            used += 1
        else:
            content = raw
        history.extend([dict(role="user", content=content), dict(role="assistant", content=reply)])
    if used > 1:
        raise ValueError("Too many prior disputes")
    return history, used


def schedule(items, seed=SEED):
    rng = random.Random(seed)
    order = list(range(len(items)))
    rng.shuffle(order)
    permutations = list(itertools.permutations(POLICIES))
    offers = []
    for group, i in enumerate(order):
        item = items[i]
        history, _ = messages(item)
        if group % len(permutations) == 0:
            rng.shuffle(permutations)
        for arm in permutations[group % len(permutations)]:
            uid = hashlib.sha256(f"voice-recall-{seed}|{i}|{arm}".encode()).hexdigest()[:24]
            offers.append(
                dict(
                    uid=uid,
                    arm=arm,
                    index=i + 1,
                    history=history,
                    notes=item["notes"],
                    text=identity(item["question"]),
                )
            )
    return offers


def sources(src):
    return {f: sha(src / f) for f in ("input.json", "criteria.json")}


def freeze(src):
    items, keys = (json.loads((src / name).read_text()) for name in ("input.json", "criteria.json"))
    if (
        len(items) != 48
        or len({x["notes"] for x in items}) != 48
        or Counter(k["group"] for k in keys) != Counter(dict.fromkeys(GROUPS, 8))
    ):
        raise ValueError("Wrong group or item count")
    for item, key in zip(items, keys, strict=True):
        check(key, ("reference", "reason", "group"))
        _, uncertain = messages(item)
        if (
            not key["reference"].strip()
            or not key["reason"].strip()
            or uncertain != (key["group"] != "clean")
        ):
            raise ValueError("Bad scoring evidence")
    return dict(
        inputs=sources(src),
        policies=POLICIES,
        profiles=PROFILES,
        seed=SEED,
        sources={str(p): sha(p) for p in METHOD},
        offers=schedule(items),
    )


def verify(folder, src):
    seal = json.loads((folder / "seal.json").read_text())
    if seal != freeze(src):
        raise ValueError("Study changed after freeze")
    return seal


def collected(folder, src):
    seal = verify(folder, src)
    rows = seal["offers"]
    plan = json.loads((folder / "trial/plan.json").read_text())
    if plan != {k: seal[k] for k in ("offers", "policies", "profiles")} | dict(
        answer_sha256=sha(Path("workers/answer.py"))
    ):
        raise ValueError("Study plan mismatch")
    keys = json.loads((src / "criteria.json").read_text())
    log = [json.loads(s) for s in (folder / "trial/records.jsonl").read_text().splitlines()]
    n, _ = previous(log, rows)
    if n != len(rows):
        raise ValueError("Incomplete run")
    records = {r["uid"]: r for r in log if r["state"] == "completed"}
    for o in rows:
        k = keys[o["index"] - 1]
        response = records.get(o["uid"], {})
        success = bool(response)
        if success and (
            response.get("status") != "response.completed"
            or not response.get("answer", "").strip()
            or "first" not in response
        ):
            raise ValueError("Unverified completion")
        yield dict(
            uid=o["uid"],
            index=o["index"],
            arm=o["arm"],
            category=k["group"],
            notes=o["notes"],
            history=json.dumps(o["history"], ensure_ascii=False),
            question=o["text"],
            recognized=o["text"],
            required=k["reference"],
            forbidden="Scoring rationale. " + k["reason"],
            answer=response.get("answer", ""),
            completed=success,
            first_ms=response.get("first"),
            sentence_ms=response.get("sentence", response.get("total")),
            model=response.get("model"),
            tier=response.get("tier"),
        )


def summarize(rows):
    for category in ("all", *GROUPS):
        group = [x for x in rows if category == "all" or x["category"] == category]
        for base in text_panels.summary(group):
            current = [r for r in group if r["arm"] == base["arm"]]
            times = sorted(r["sentence_ms"] for r in current if r["completed"])
            by_arm = {(r["arm"], r["index"]): r["accepted"] for r in group}
            result = dict(
                category=category,
                **base,
                p95_ms=times[math.ceil(0.95 * len(times)) - 1] if times else None,
            )
            for arm in ("ordinary", "recall"):
                deltas = [int(r["accepted"]) - int(by_arm[arm, r["index"]]) for r in current]
                result["gained_vs_" + arm] = deltas.count(1)
                result["lost_vs_" + arm] = deltas.count(-1)
            yield result


def publish(folder, src, dest):
    rows = list(collected(folder, src))
    panel = folder / "panel"
    markers = {
        str(p.relative_to(folder)): sha(p)
        for p in (folder / "seal.json", folder / "trial/plan.json", folder / "trial/records.jsonl")
    }
    if not dest:
        text_panels.export(rows, panel)
        (panel / "evidence.json").write_text(json.dumps(markers, indent=2) + "\n")
        return
    if json.loads((panel / "evidence.json").read_text()) != markers:
        raise ValueError("Evidence changed during review")
    graded = list(text_panels.decisions(rows, panel))
    dest.mkdir(parents=True, exist_ok=False)
    sheet(dest / "decisions.csv", graded)
    sheet(dest / "summary.csv", list(summarize(graded)))
    with zipfile.ZipFile(dest / "method.zip", "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in [*METHOD, src / "input.json", src / "criteria.json"]:
            archive.writestr(str(path) if path in METHOD else "writer/" + path.name, path.read_bytes())
    (dest / "source.json").write_text(
        json.dumps(
            dict(evidence=markers, **{k: v for k, v in verify(folder, src).items() if k != "offers"}),
            indent=2,
        )
        + "\n"
    )


async def main(folder, src, action, dest=None, paid=False):
    if paid != (action in {"run", "resume"}) or (dest is not None) != (action == "report"):
        raise ValueError("Use --paid for dispatch only and --dest for report only")
    if action == "freeze":
        data = freeze(src)
        folder.mkdir(parents=True, exist_ok=False)
        (folder / "seal.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        print("Sealed", len(data["offers"]), sha(folder / "seal.json"))
        return
    if paid:
        plan = verify(folder, src)
        await run(
            folder / "trial",
            paid,
            policies=POLICIES,
            profiles=PROFILES,
            offer_plan=plan["offers"],
            resume=action == "resume",
        )
    else:
        publish(folder, src, dest)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("folder", "src"):
        cli.add_argument(name, type=Path)
    cli.add_argument("action", choices=["freeze", "run", "resume", "export", "report"])
    cli.add_argument("--dest", type=Path)
    cli.add_argument("--paid", action="store_true")
    asyncio.run(main(**vars(cli.parse_args())))
