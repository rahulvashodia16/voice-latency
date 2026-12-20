"""Replay recognition events from the development index to screen private draft timing.

The only clock for an observed event is its arrival time. The synthetic pressure
scenarios additionally supply an assumed quiet trajectory and fixed lane duration.
No audio, reference answers or correctness grades participate in this replay.
"""

import argparse
import json
import math
from collections import Counter, deque
from pathlib import Path
from typing import NamedTuple

from bench.development import sheet
from bench.prefix_replay import attach, stitch
from bench.trial import load_plan, sha
from workers.turn_policy import Planner, completion, identity

DEVELOPMENT = Path("results/engineering/development")


class _PriorPacing(Planner):
    """Reproduce the previous local pacing, retaining current evidence and quotas."""

    def _worth_starting(self, source, now, n, segment, confidence, strong, state, text):
        if source != "local":
            return super()._worth_starting(source, now, n, segment, confidence, strong, state, text)
        if n < 4 or (segment is not None and segment < 3):
            return False
        if n < self._length.get("primary", 0) or not text.rstrip().endswith(("?", ".", "!")):
            return False
        if state != "direct" and not text.rstrip().endswith("?"):
            return False
        delay = 0.12 if self.spent < 3 else 0.06
        reserve = min(2, self.max_drafts // 2)
        return self.spent < self.max_drafts - reserve and now - self._last_early >= delay


class _PriorRefusal(Planner):
    def refused(self, request):
        if request in self.started:
            del self.started[request]
            self.spent -= 1


class _Prior(_PriorRefusal, _PriorPacing):
    pass


POLICIES = {
    "existing": _Prior,
    "pacing_only": _PriorRefusal,
    "rollback_only": _PriorPacing,
    "both": Planner,
}
SCENARIOS = ((8, 0), (8, 350), (8, 550), (8, 800), (8, 1000), (6, 350), (4, 350))


class Offer(NamedTuple):
    at: float
    source: str
    text: str
    eager: bool = False
    confidence: float = 0
    scores: tuple = ()
    segment: int = 0


class Estimate(NamedTuple):
    request: str
    at: float
    source: str
    starts: int
    refused: int
    local_four: int


def offers(events, origin):
    """Feed the private planner only observations available at this arrival."""
    carry = current = chosen = ""
    confidence, eager, scores = 0, False, ()
    for event in events:
        kind = event["event"]
        at = (event["ns"] - origin) / 1e6
        if kind == "continuation":
            carry, current, chosen = chosen, "", ""
            yield Offer(at, "split", carry)
        elif kind == "selection":
            chosen = event["text"]
            yield Offer(at, "end", chosen)
        elif kind == "resumed":
            eager = False
            yield Offer(at, "resume", "")
        elif not chosen and kind in ("raw_interim", "proposal", "preview"):
            if kind == "preview":
                if event.get("source", "local") != "local":
                    continue
                local = stitch(current, event["text"])
                if local:
                    yield Offer(at, "local", attach(carry, local), segment=len(local.split()))
            else:
                current = event["text"]
                confidence = event.get("confidence") or 0
                eager = kind == "proposal"
                scores = tuple(event.get("scores", ()))
            if current:
                yield Offer(
                    at,
                    "primary",
                    attach(carry, current),
                    eager,
                    confidence,
                    () if carry else scores,
                    len(current.split()),
                )


def replay(stream, policy, cap, lane_ms, *, private=None):
    planner = policy(max_drafts=cap, max_speech=1, coordinate=True)
    pending, launched, intents = deque(), {}, set()
    starts = refused = local_four = intent_count = 0
    for event in stream:
        now, source, text = event.at, event.source, event.text
        # Abandoning a writer does not release its provider lane. Simulated
        # lanes expire at their own terminal times, even after a forced split.
        while pending and pending[0] <= now:
            pending.popleft()
        if source == "prediction":
            # Optional offline extension. A guess is never an observation,
            # intent classifier, audio grant, or reason to alter selection.
            if private is None:
                raise ValueError("Unrequested private proposal")
            if text not in launched and private.admit(text, now, planner, len(pending)):
                launched[text] = (now, source)
                starts += 1
                pending.append(now + lane_ms)
            continue
        if source == "split":
            launched.clear()
            # A split forgets the old writer but retains the turn-wide intent quota.
            intents.clear()
            planner.resume(split=True, prefix=text)
        elif source == "resume":
            planner.resume()
        elif source == "end":
            selected = planner.final(text)
            if selected not in launched:
                starts += 1
                pending.append(now + lane_ms)
            if completion(text) == "ambiguous" and selected not in intents:
                pending.append(now + lane_ms)
            at, owner = launched.get(selected, (now, "end"))
        else:
            quiet = max(0, now - 50) if lane_ms else 0
            candidate = planner.observe(
                text,
                source,
                now / 1000,
                eager=event.eager,
                confidence=event.confidence,
                quiet=quiet,
                scores=event.scores,
                segment=event.segment,
            )
            if not candidate:
                continue
            request, voice = candidate
            if request not in launched:
                if len(pending) >= 4:
                    planner.refused(request)
                    refused += 1
                    continue
                launched[request] = (now, source)
                starts += 1
                local_four += int(source == "local" and len(text.split()) == 4)
                pending.append(now + lane_ms)
            if (
                voice
                and intent_count < 2
                and request not in intents
                and completion(text) == "ambiguous"
                and len(text.split()) >= 3
                and (event.confidence >= 0.08 or quiet >= 40 or text.endswith(("?", ".", "!")))
            ):
                intents.add(request)
                intent_count += 1
                pending.append(now + lane_ms)
    return Estimate(selected, at, owner, starts, refused, local_four)


def collect():
    cases = {}
    coverage = []
    for bundle in json.loads((DEVELOPMENT / "pacing" / "index.json").read_text()):
        for name in bundle["runs"]:
            folder = Path("runs") / name
            plan, log = load_plan(folder)
            offered = sum(map(len, plan["calls"].values()))
            counts = Counter()
            for record in log:
                if record["state"] != "recorded":
                    continue
                label = record["label"]
                path = folder / (label + ".json")
                if sha(path) != record["record_sha256"]:
                    raise ValueError("Changed development recording")
                trial = json.loads(path.read_text())
                turns = trial["turns"]
                for i, turn in enumerate(turns):
                    start = turn["ns"]
                    stop = turns[i + 1]["ns"] if i + 1 < len(turns) else math.inf
                    events = [e for e in trial["events"] if start <= e["ns"] < stop]
                    finals = [e["text"] for e in events if e["event"] == "final" and e.get("text")]
                    ends = [e for e in events if e["event"] == "selection"]
                    if len(finals) != 1 or not ends or ends[-1]["text"] != finals[0]:
                        counts["ambiguous_final"] += 1
                        continue
                    if ends[-1].get("hint"):
                        counts["logged_hint"] += 1
                        continue
                    stream = list(offers(events, start + round(turn["end_ms"] * 1e6)))
                    target = identity(finals[0])
                    if replay(stream, _Prior, 8, 0).request != target:
                        counts["changed_evidence"] += 1
                        continue
                    key = name, label, i + 1
                    if key in cases:
                        raise ValueError("Duplicate development turn")
                    cases[key] = stream, target
                    counts["eligible"] += 1
            coverage.append(
                dict(
                    run=name,
                    offered=offered,
                    unrecorded=offered - sum(counts.values()),
                    ambiguous_final=counts["ambiguous_final"],
                    logged_hint=counts["logged_hint"],
                    changed_evidence=counts["changed_evidence"],
                    eligible=counts["eligible"],
                )
            )
    return cases, coverage


def screen(dest):
    cases, coverage = collect()
    summary, timing = [], []
    for cap, lane in SCENARIOS:
        estimates = {}
        for name, policy in POLICIES.items():
            output = estimates[name] = {}
            for key, (stream, target) in cases.items():
                value = replay(stream, policy, cap, lane)
                if value.request != target:
                    raise ValueError("Policy changed the request")
                output[key] = value
            prior = estimates["existing"]
            delta = [prior[k].at - v.at for k, v in output.items()]
            values = output.values()
            summary.append(
                dict(
                    simulation="fixed_lane_and_quiet" if lane else "no_pressure_or_quiet",
                    draft_cap=cap,
                    assumed_lane_ms=lane,
                    policy=name,
                    eligible=len(output),
                    estimated_starts=sum(v.starts for v in values),
                    estimated_before_minus200=sum(v.at < -200 for v in values),
                    estimated_before_minus120=sum(v.at < -120 for v in values),
                    estimated_before_end=sum(v.at < 0 for v in values),
                    estimated_at_selection=sum(v.source == "end" for v in values),
                    estimated_earlier75=sum(x >= 75 for x in delta),
                    estimated_later75=sum(x <= -75 for x in delta),
                    estimated_refusals=sum(v.refused for v in values),
                    estimated_four_word_local_starts=sum(v.local_four for v in values),
                    turns_with_changed_four_word_count=sum(
                        v.local_four != prior[k].local_four for k, v in output.items()
                    ),
                )
            )
        if not lane:
            for key, base in estimates["existing"].items():
                paced = estimates["pacing_only"][key]
                timing.append(
                    dict(
                        run=key[0],
                        worker=key[1],
                        turn=key[2],
                        final_words=len(base.request.split()),
                        estimated_existing_ms=round(base.at, 2),
                        estimated_pacing_only_ms=round(paced.at, 2),
                        estimated_gain_ms=round(base.at - paced.at, 2),
                        existing_source=base.source,
                        pacing_only_source=paced.source,
                        estimated_existing_starts=base.starts,
                        estimated_pacing_only_starts=paced.starts,
                    )
                )
    dest.mkdir(parents=True, exist_ok=True)
    sheet(dest / "coverage.csv", coverage)
    sheet(dest / "scenarios.csv", summary)
    sheet(dest / "timing.csv", timing)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=DEVELOPMENT / "pacing")
    screen(cli.parse_args().out)
