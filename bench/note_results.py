"""Deduplicate blind reviews and compare proposed short replies with fallback."""

import argparse
import json
import statistics
from pathlib import Path

from bench.development import sheet
from bench.note_study import combined, seal
from bench.reply_policy import previous
from bench.text_panels import decisions, digest, export
from bench.trial import sha
from workers.answer import POLICY


def key(index, answer):
    return digest(json.dumps([index, answer], ensure_ascii=False))


def evidence(folder, source, rubric):
    original = json.loads((folder / "frozen.json").read_text())
    if original != seal(source, original["split"]):
        raise ValueError("Changed sources")
    if sha(rubric) != "1349b1e88e7dd2eb5897e3e72feadd4a28c39b8bce4baa7f9b7b284cc5259b13":
        raise ValueError("Different review criteria")
    offset = 0 if original["split"] == "development" else 36
    refs = {r["id"]: r for r in json.loads(rubric.read_text())}
    proposals = json.loads((folder / "proposals.json").read_text())
    if proposals != list(combined(folder, original)):
        raise ValueError("Different local answers")
    path = folder / "cloud"
    cloud = json.loads((path / "plan.json").read_text())
    if (
        cloud["offers"] != original["control"]
        or cloud["policies"] != {"ordinary": POLICY}
        or cloud["answer_sha256"] != original["hashes"]["workers/answer.py"]
    ):
        raise ValueError("Changed provider requests")
    log = [json.loads(line) for line in (path / "records.jsonl").read_text().splitlines()]
    done, _ = previous(log, original["control"])
    if done != len(original["control"]):
        raise ValueError("Incomplete control")
    returned = {r["uid"]: r for r in log if r["state"] == "completed"}
    unique = {}
    records = []
    for offer in original["control"]:
        i = offer["index"] + offset
        u = offer["uid"]
        reply = returned.get(u, {})
        control = reply.get("answer", "")
        labels = refs[i]
        variants = {"cloud": (control, reply.get("sentence", reply.get("total")))}
        for item in proposals:
            if item["uid"] != u:
                continue
            for rule, text in item["proposals"].items():
                if rule in {"local_quote", "grammar"} and item["model"] == "full":
                    continue
                if rule == "grammar":
                    elapsed = None
                elif rule == "local_quote":
                    elapsed = item["generation_ms"]
                elif rule == "agreement":
                    # Timing of two independent runs, not simultaneous inference.
                    elapsed = None
                else:
                    elapsed = item["extraction_ms"]
                variants[item["model"] + "_" + rule] = (text, elapsed)
        for arm, (answer, ms) in variants.items():
            if answer:
                uid = key(i, answer)
                unique[uid] = dict(
                    index=i,
                    uid=uid,
                    completed=True,
                    notes=offer["notes"],
                    question=offer["text"],
                    recognized=offer["text"],
                    history="[]",
                    required=labels["criterion"],
                    forbidden="",
                    answer=answer,
                )
            records.append(
                dict(
                    arm=arm,
                    index=i,
                    category=labels["category"],
                    candidate=bool(answer),
                    output=key(i, answer) if answer else None,
                    control=key(i, control) if control else None,
                    elapsed_ms=ms if answer else None,
                )
            )
    return list(unique.values()), records


def comparison(rows, grades):
    evidence = {r["uid"]: r for r in grades}
    for row in rows:
        output = evidence.get(row["output"], {})
        base = evidence.get(row["control"], {})
        effective = output or base
        ok = bool(effective.get("accepted"))
        prior = bool(base.get("accepted"))
        yield {
            **row,
            "local": bool(output and row["arm"] != "cloud"),
            "correct_without_fallback": bool(output.get("accepted")),
            "with_fallback": ok,
            "control_correct": prior,
            "lost": int(prior and not ok),
            "gained": int(ok and not prior),
        }


def summarize(rows):
    for arm in sorted({r["arm"] for r in rows}):
        group = [r for r in rows if r["arm"] == arm]
        ms = [r["elapsed_ms"] for r in group if r["elapsed_ms"] is not None]
        accepted = sum(r["correct_without_fallback"] for r in group)
        taken = sum(r["candidate"] for r in group)
        yield dict(
            arm=arm,
            n=len(group),
            returned=taken,
            accepted=accepted,
            bad=taken - accepted,
            with_fallback=sum(r["with_fallback"] for r in group),
            lost=sum(r["lost"] for r in group),
            gained=sum(r["gained"] for r in group),
            median_ms=round(statistics.median(ms), 3) if ms else None,
        )


def main(args):
    unique, entries = evidence(args.folder, args.source, args.rubric)
    stamp = digest(json.dumps([unique, entries], sort_keys=True))
    marker = args.panel / "packets.sha"
    if not args.out:
        export(unique, args.panel)
        marker.write_text(stamp + "\n")
        return
    if marker.read_text().strip() != stamp:
        raise ValueError("Changed packets")
    judged = list(decisions(unique, args.panel))
    rows = list(comparison(entries, judged))
    summary = list(summarize(rows))
    args.out.mkdir(parents=True, exist_ok=False)
    sheet(args.out / "judgments.csv", judged)
    sheet(args.out / "decisions.csv", rows)
    sheet(args.out / "summary.csv", summary)
    for line in summary:
        print(*line.values())


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("folder", "source", "rubric", "panel", "--out"):
        cli.add_argument(name, type=Path)
    main(cli.parse_args())
