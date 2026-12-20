"""Estimate early private draft opportunities without treating replay as an audio test.

Candidates may *only* be consumed if a later primary endpoint independently
produces exactly their text under the worker's identity rule. The alternate
merger cannot change endpoint, transcript, evidence, or release authority.
The replayer is optimistic about capacity and omits any prompt that needs
a low-confidence hint. Prior text comes from the live partial stream only.
"""

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from bench.development import sheet
from bench.trial import load_plan, sha
from workers.turn_policy import completion, identity, tokens


def stitch(speech, local, *, mode="existing"):
    earlier, words = tokens(speech), tokens(local)
    if not earlier or not words or words[0] == earlier[0] or mode == "raw":
        return local
    if mode == "existing" and len(words) >= len(earlier):
        return local
    parts = speech.split()
    # The independent decoder can race ahead of a slower primary. Compare
    # the *start* of a local sentence even when the local phrase is longer.
    spans = []
    for i in range(1, len(earlier)):
        k = 0
        for a, b in zip(earlier[i:], words, strict=False):
            if a != b:
                break
            k += 1
        if parts[i - 1].endswith((".", "?", "!")) and k >= 2:
            spans.append(i)
        elif mode == "unique" and k >= 3 and i + k == len(earlier):
            spans.append(i)
    if len(spans) == 1:
        return " ".join((*parts[: spans[0]], local))
    return local if len(words) >= len(earlier) else ""


def attach(left, right):
    return (left + " " + right).strip()


def sightings(events, mode):
    """Yield every available causal text without referring to a future transcript."""
    carry = current = selected = local = ""
    for e in events:
        kind = e["event"]
        t = e["ns"]
        if kind in {"raw_interim", "proposal"}:
            current = e["text"]
            yield t, attach(carry, current), "primary"
            if local and mode in {"recheck", "unique"}:
                candidate = stitch(current, local, mode=mode)
                if candidate:
                    yield t, attach(carry, candidate), "rechecked"
        elif kind == "preview" and e.get("source", "local") == "local":
            local = e["text"]
            candidate = stitch(current, local, mode=mode)
            if candidate:
                yield t, attach(carry, candidate), "preview"
        elif kind == "selection":
            selected = e["text"]
        elif kind == "continuation":
            carry = selected
            current = selected = local = ""


def metrics(events, origin):
    final = [e for e in events if e["event"] == "final" and e.get("text")]
    if len(final) != 1:
        return {"excluded": "split_or_missing"}
    selected = [e for e in events if e["event"] == "selection" and e["ns"] <= final[0]["ns"]]
    if not selected or identity(selected[-1]["text"]) != identity(final[0]["text"]):
        return {"excluded": "unmatched_selection"}
    if selected[-1].get("hint"):
        return {"excluded": "alternative_hearing"}
    stop = selected[-1]["ns"]
    history = [e for e in events if e["ns"] < stop]
    goal = identity(final[0]["text"])

    def ms(t):
        return round((t - origin) / 1e6, 2)

    made = [e["ns"] for e in events if e["event"] == "draft_request" and identity(e["text"]) == goal]
    r = dict(excluded="", selection=ms(stop), actual=ms(min([stop, *made])))
    for mode in ("raw", "existing", "extend", "recheck", "unique"):
        seen = {}
        for ns, s, source in sightings(history, mode):
            if completion(s) == "fragment":
                continue
            seen.setdefault(identity(s), (ns, source))
        first, originator = seen.get(goal, (stop, "end"))
        r[mode] = ms(first)
        r[mode + "_source"] = originator
        r[mode + "_possibilities"] = len(seen)
    return r


def collect(folder):
    _, events = load_plan(folder)
    for entry in events:
        if entry["state"] != "recorded":
            continue
        path = folder / (entry["label"] + ".json")
        if sha(path) != entry["record_sha256"]:
            raise ValueError("Changed trial")
        j = json.loads(path.read_text())
        for i, t in enumerate(j["turns"]):
            until = j["turns"][i + 1]["ns"] if i + 1 < len(j["turns"]) else math.inf
            stamp = t["ns"]
            ev = [e for e in j["events"] if stamp <= e["ns"] < until]
            m = metrics(ev, stamp + round(t["end_ms"] * 1e6))
            yield dict(run=folder.name, worker=j["worker"], turn=i + 1, **m)


def report(entries):
    judged = [r for r in entries if not r["excluded"]]
    print(
        len(entries),
        "offers",
        len(judged),
        "with one committed primary and no hint",
        Counter(e["excluded"] for e in entries),
    )
    for arm in ("actual", "raw", "existing", "extend", "recheck", "unique"):
        t = [r[arm] for r in judged]
        print(
            arm,
            [sum(x < threshold for x in t) for threshold in (-200, -120, 0, 100)],
            "earlier/later by 75+ ms than existing",
            sum(x[arm] + 75 <= x["existing"] for x in judged),
            sum(x[arm] >= x["existing"] + 75 for x in judged),
            "gross",
            sum(x.get(arm + "_possibilities", 0) for x in judged),
        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    cli.add_argument("runs", nargs="+", type=Path)
    opts = cli.parse_args()
    rows = [x for f in opts.runs for x in collect(f)]
    sheet(opts.out, rows)
    report(rows)
