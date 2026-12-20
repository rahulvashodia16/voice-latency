"""Offline estimate of an earlier private disputed-name request.

Spend a single opportunity at the first direct, punctuated question with a
name collision in the notes. This replay estimates lead only. It cannot
predict returned sound or authorize a real request. No labels are read.
"""

import argparse
import json
from pathlib import Path
from statistics import median

from bench.development import sheet
from bench.trial import load_plan, sha
from workers.answer import disputed_word
from workers.phonetics import NoteSounds
from workers.turn_policy import completion, identity


def alternate(notes, sounds, text):
    plain = identity(text)
    request = sounds.request(plain)
    return disputed_word(notes, plain, request)


def opportunity(data):
    trace = data["events"]
    notes = data["notes"]
    sounds = NoteSounds(notes)
    chosen, when, origin = None, None, None
    for event in trace:
        if event["event"] in ("flux_trigger", "selection", "continuation"):
            break
        if event["event"] not in ("preview", "raw_interim"):
            continue
        text = event.get("text", "").strip()
        if not text.endswith("?") or len(text.split()) < 4 or completion(text) != "direct":
            continue
        chosen = alternate(notes, sounds, text)
        if chosen:
            when, origin = event["ns"], event["event"]
            break
    # Inspect the outcome only after the prospective choice has been fixed.
    disputed = [e for e in trace if e["event"] == "draft_request" and e.get("dispute")]
    split = sum(e["event"] == "flux_trigger" for e in trace) != 1
    matched = bool(
        chosen
        and len(disputed) == 1
        and not split
        and alternate(notes, sounds, disputed[0]["text"]) == chosen
    )
    return dict(
        early=chosen is not None,
        origin=origin,
        dispatched=len(disputed),
        split=split,
        potential_match=matched,
        lead_ms=round((disputed[0]["ns"] - when) / 1e6, 2) if matched else None,
    )


def evaluate(folder):
    plan, events = load_plan(folder)
    if not plan["settings"].get("separate") or not plan["settings"].get("resolve_disputes"):
        raise ValueError("Requires isolated dispute trials")
    for label in plan["calls"]:
        records = [r for r in events if r["label"] == label and r["state"] == "recorded"]
        if not records:
            yield dict(label=label, recorded=False)
            continue
        path = folder / (label + ".json")
        if len(records) != 1 or sha(path) != records[0]["record_sha256"]:
            raise ValueError("Changed trial")
        yield dict(label=label, recorded=True, **opportunity(json.loads(path.read_text())))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = list(evaluate(args.folder))
    sheet(args.output, rows)
    leads = [r["lead_ms"] for r in rows if r.get("potential_match")]
    print(
        len(rows),
        "planned",
        sum(r["recorded"] for r in rows),
        "recorded",
        sum(r.get("early", 0) for r in rows),
        "private",
        len(leads),
        "potential matches",
        median(leads) if leads else None,
        "median ms",
    )
