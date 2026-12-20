"""Causal screening of private text timing. No scoring of caller audio or truth.

Use the observed recognition sequence in arrival order. No unrecorded VAD,
audio, conversation history, answer labels, or future endpoint information
is available to choose a launch. Count conservative estimates of text calls.
"""

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from bench.development import sheet
from bench.prefix_replay import attach, stitch
from bench.trial import load_plan, sha
from workers.turn_policy import Evidence, completion, identity


def offers(events):
    """Reconstruct a candidate request stream for each recognition segment."""
    carry, current, chosen = "", "", ""
    evidence = Evidence()
    last_scores = ()
    primary_eager = False
    previous_confidence = 0
    for event in events:
        kind = event["event"]
        now = event["ns"] / 1e9
        if kind == "continuation":
            yield {"op": "split"}
            evidence.reset()
            carry, current, chosen = chosen, "", ""
            continue
        if kind == "selection":
            chosen = event["text"]
            yield dict(
                op="end", at=now, request=evidence.request(identity(chosen), event.get("scores", ()))
            )
            continue
        if chosen:
            continue
        proposals = []
        if kind in ("raw_interim", "proposal"):
            current = event["text"]
            last_scores = event.get("scores", ())
            primary_eager = kind == "proposal"
            previous_confidence = event.get("confidence") or 0
        elif kind == "preview" and event.get("source", "local") == "local":
            local = stitch(current, event["text"])
            if local:
                proposals.append(("local", local, (), False, 0))
        elif kind == "resumed":
            primary_eager = False
            continue
        else:
            continue
        if current:
            proposals.append(("primary", current, last_scores, primary_eager, previous_confidence))
        for source, part, scores, eager, confidence in proposals:
            text = attach(carry, part)
            evidence.observe(text, source)
            prompt = evidence.request(identity(text), scores if not carry else ())
            yield dict(
                op="observe",
                state=completion(text),
                n=len(text.split()),
                at=now,
                request=prompt,
                source=source,
                stop=text.endswith(("?", ".", "!")),
                question=text.endswith("?"),
                eager=eager,
                confidence=confidence,
                segment=len(part.split()),
            )


def accept(rule, offer, spent, elapsed, latest, cap=8):
    n = offer["n"]
    local = offer["source"] == "local"
    strong = offer["eager"] or offer["confidence"] >= 0.08
    state = offer["state"]
    if spent >= cap or state == "fragment":
        return False
    if rule == "baseline":
        if n < 3 and not offer["eager"]:
            return False
        if local and (n < 4 or not offer["stop"] or (state != "direct" and not offer["question"])):
            return False
        if not strong and not local and offer["confidence"] < 0.03:
            return False
        reserve = 2 if local else int(not strong)
        return spent < cap - reserve and (strong or elapsed >= (0.1 if local and offer["stop"] else 0.2))
    if rule == "primary":
        return not local and strong and (n >= 3 or offer["eager"])
    if rule in {"flow", "paired", "budget", "recent"}:
        if offer["eager"]:
            return True
        if offer["segment"] < 3 or n < 4:
            return False
        if local:
            if not offer["stop"] or (state != "direct" and not offer["question"]):
                return False
            primary = latest.get("primary")
            if primary and primary["n"] > n:
                return False
            reserve = 2 if rule == "budget" else 1
            delay = 0.12 if spent < 3 else 0.06
            return spent < cap - reserve and elapsed >= delay
        preview = latest.get("local")
        if (
            preview
            and preview["n"] > n + 1
            and offer["at"] - preview["at"] < 0.4
            and offer["confidence"] < 0.3
        ):
            return False
        if (
            rule == "paired"
            and preview
            and n == preview["n"]
            and offer["confidence"] >= 0.03
            and elapsed >= 0.10
        ):
            return spent < cap - 1
        return strong and (rule != "recent" or elapsed >= 0.08 or offer["confidence"] >= 0.3)
    if rule in {"stagger", "ahead", "cautious", "steady"}:
        if offer["eager"]:
            return True
        if n < 4 or offer["segment"] < 3:
            return False
        if not local:
            preview = latest.get("local")
            if preview and preview["n"] > n and offer["at"] - preview["at"] < 0.5:
                return False
            return strong and (rule not in {"ahead", "steady"} or elapsed >= 0.10)
        if not offer["stop"] or (state != "direct" and not offer["question"]):
            return False
        primary = latest.get("primary")
        if primary and n < primary["n"]:
            return False
        if spent >= cap - 1:
            return False
        if rule == "steady":
            return elapsed >= 0.15
        if rule == "cautious":
            return elapsed >= 0.10
        return elapsed >= (0.16 if spent < 3 else 0.06)
    if strong:
        return n >= 3 or offer["eager"]
    if local:
        if n < 4 or not offer["stop"] or (state != "direct" and not offer["question"] and n < 5):
            return False
        if offer["segment"] < 3:
            return False
        if rule == "priority":
            return elapsed >= 0.06 and spent < cap - 1
        if rule == "window":
            return elapsed >= 0.15 and spent < cap - 1
        if rule == "late":
            return elapsed >= 0.08 and spent < cap - 1 and (n >= 5 or state == "direct")
        if rule == "specific":
            return (
                elapsed >= 0.06
                and spent < cap - 1
                and (n >= 5 or state == "direct")
                and (offer["question"] or state == "direct")
            )
        if rule == "all":
            return spent < cap
    if rule in {"priority", "window", "late", "specific", "all"}:
        return False
    raise ValueError("Unknown policy")


def replay(events, rule, cap=8):
    launches = {}
    spent = observed = selected = 0
    at = -math.inf
    latest = {}
    last = None
    for e in events:
        if e["op"] == "split":
            launches.clear()
            latest.clear()
            last = None
        elif e["op"] == "end":
            candidate = launches.get(e["request"])
            if not candidate:
                selected += 1
            last = (
                candidate["at"] if candidate else e["at"],
                e["at"],
                candidate["source"] if candidate else "end",
                e["request"],
            )
        else:
            observed += 1
            latest[e["source"]] = e
            if e["request"] in launches:
                continue
            if accept(rule, e, spent, e["at"] - at, latest, cap):
                launches[e["request"]] = e
                at = e["at"]
                spent += 1
    if not last:
        return None
    when, end, source, request = last
    return dict(
        calls=spent + selected,
        private=spent,
        observations=observed,
        lead=round((end - when) * 1000, 2),
        at=when,
        source=source,
        request=request,
    )


RULES = (
    "baseline",
    "primary",
    "priority",
    "window",
    "specific",
    "late",
    "all",
    "stagger",
    "ahead",
    "cautious",
    "steady",
    "flow",
    "paired",
    "budget",
    "recent",
)


def collect(folder):
    _, log = load_plan(folder)
    for rec in log:
        if rec["state"] != "recorded":
            continue
        path = folder / (rec["label"] + ".json")
        if sha(path) != rec["record_sha256"]:
            raise ValueError("Different recording")
        j = json.loads(path.read_text())
        for i, t in enumerate(j["turns"]):
            ns = t["ns"]
            end = j["turns"][i + 1]["ns"] if i + 1 < len(j["turns"]) else math.inf
            ev = [e for e in j["events"] if ns <= e["ns"] < end]
            finals = [e for e in ev if e["event"] == "final" and e.get("text")]
            targets = [e for e in ev if e["event"] == "selection"]
            if (
                len(finals) != 1
                or not targets
                or targets[-1]["text"] != finals[0]["text"]
                or targets[-1].get("hint")
            ):
                continue
            series = list(offers(ev))
            reference = identity(finals[0]["text"])
            for rule in RULES:
                sim = replay(series, rule)
                if not sim or sim.pop("request") != reference:
                    continue
                sim["nominal_ms"] = round((sim.pop("at") - ns / 1e9) * 1000 - t["end_ms"], 2)
                yield dict(run=folder.name, worker=rec["label"], turn=i + 1, rule=rule, **sim)


def summarize(items):
    out = []
    left = {
        (r["run"], r["worker"], r["turn"]): r["nominal_ms"] for r in items if r["rule"] == "baseline"
    }
    for rule in RULES:
        group = [r for r in items if r["rule"] == rule]
        deltas = [left[(r["run"], r["worker"], r["turn"])] - r["nominal_ms"] for r in group]
        if len(deltas) != len(left):
            raise ValueError("Unpaired inputs")
        distribution = Counter(r["source"] for r in group)
        out.append(
            dict(
                rule=rule,
                n=len(group),
                starts=sum(r["calls"] for r in group),
                primary=distribution["primary"],
                local=distribution["local"],
                at_end=distribution["end"],
                before_200=sum(r["nominal_ms"] < -200 for r in group),
                before_120=sum(r["nominal_ms"] < -120 for r in group),
                before_zero=sum(r["nominal_ms"] < 0 for r in group),
                earlier75=sum(d >= 75 for d in deltas),
                later75=sum(d <= -75 for d in deltas),
            )
        )
    return out


def public(manifest, logs):
    """Separate paced microphone probes. No measured agent or reply timing."""
    clips = json.loads(manifest.read_text())["turns"]
    samples = {}
    for path in logs:
        for line in path.read_text().splitlines():
            row = json.loads(line)
            if row["system"] not in {"regional-en", "local"}:
                continue
            file = row["source"]
            if row["sha256"] != sha(manifest.parent / file):
                raise ValueError("Changed probe audio")
            pair = samples.setdefault(file, {})
            if row["system"] in pair:
                raise ValueError("Duplicate ASR capture")
            pair[row["system"]] = row
    for i, clip in enumerate(clips, 1):
        pair = samples[clip["file"]]
        if pair["regional-en"]["ends"] != 1:
            raise ValueError("Public primary capture lacks a unique end")
        events = []
        for name in ["regional-en", "local"]:
            for e in pair[name]["events"]:
                if not e["text"]:
                    continue
                kind = (
                    "preview"
                    if name == "local"
                    else {
                        "Update": "raw_interim",
                        "TurnResumed": "raw_interim",
                        "EagerEndOfTurn": "proposal",
                        "EndOfTurn": "selection",
                    }.get(e["event"])
                )
                if not kind:
                    continue
                events.append(
                    dict(
                        ns=round(e["time_ms"] * 1e6),
                        event=kind,
                        text=e["text"],
                        confidence=e["confidence"],
                        scores=[w.get("confidence") for w in e["words"]],
                    )
                )
        stream = list(offers(sorted(events, key=lambda e: e["ns"])))
        for rule in RULES:
            result = replay(stream, rule)
            result.pop("request")
            result["nominal_ms"] = round(result.pop("at") * 1000 - clip["end_ms"], 2)
            yield dict(run="paced", worker="regional-en", turn=i, rule=rule, **result)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dest", type=Path)
    p.add_argument("runs", nargs="+", type=Path)
    p.add_argument("--public", type=Path)
    a = p.parse_args()
    prefix = "paced" if a.public else "draft"
    trials = list(public(a.public, a.runs)) if a.public else [r for run in a.runs for r in collect(run)]
    sheet(a.dest / (prefix + "-budget.csv"), trials)
    sheet(a.dest / (prefix + "-summary.csv"), summarize(trials))
