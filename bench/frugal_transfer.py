"""Separate development test of reducing private drafts. No live policy changes.

The clock and the target are only for offline comparisons. The candidate
receives the same arriving event stream as the other two planners.
"""

import csv
import json
import math
from collections import Counter, deque
from pathlib import Path

from bench.draft_admission import SkipPrefix
from bench.draft_pacing import SCENARIOS, Estimate, collect, offers
from bench.outcomes import receipt_windows
from bench.seal import verify
from bench.trial import load_plan, sha
from workers.turn_policy import Planner, completion, identity

ROOT = Path("results/engineering/development/frugal")
BASELINE = "4e46bd89c130841f16ebf6cd1b19b5e803fc386731863b37d3292d86c9f6c488"
STUDIES = (
    "6239e4ec89f532d668fa875b9061ea240184412ed0164ad4352da3267251bb0e",
    "38c73ab16f8d039a7445b90f62d124da125c666fc4d54da994f7a0ddcfb36adf",
)


class ConfirmFragment(SkipPrefix):
    _local_reading = None

    def resume(self, *, split=False, prefix=""):
        self._local_reading = None
        return super().resume(split=split, prefix=prefix)

    def observe(self, text, source, now, **evidence):
        if source == "local":
            key = identity(text)
            self._unconfirmed = (
                evidence.get("quiet", 0) < 40
                and key != self._primary_text
                and key != self._local_reading
            )
            self._local_reading = key
        # Even a deferred request must contribute its usual evidence.
        return super().observe(text, source, now, **evidence)

    def _worth_starting(self, source, now, n, segment, confidence, strong, state, text):
        if (
            source == "local"
            and not strong
            and state == "ambiguous"
            and self._unconfirmed
            and text.rstrip().endswith("?")
            and completion(identity(text)) == "fragment"
        ):
            return False
        return super()._worth_starting(source, now, n, segment, confidence, strong, state, text)


class Decoupled(ConfirmFragment):
    def __init__(self, **settings):
        super().__init__(**settings)
        self._deferred = set()
        self._carried_credits = 0

    def _pacing_count(self):
        return self.spent + self._carried_credits + len(self._deferred.difference(self.started))

    def resume(self, *, split=False, prefix=""):
        if split:
            self._carried_credits = min(3, self._pacing_count() - self.spent)
            self._deferred.clear()
        return super().resume(split=split, prefix=prefix)

    def _worth_starting(self, source, now, n, segment, confidence, strong, state, text):
        if source != "local":
            return super()._worth_starting(source, now, n, segment, confidence, strong, state, text)
        # Same local gates as the pinned Planner, with just the phase count changed.
        if n < 4 or (segment is not None and segment < 3):
            return False
        if n < self._length.get("primary", 0) or not text.rstrip().endswith(("?", ".", "!")):
            return False
        if state != "direct" and not text.rstrip().endswith("?"):
            return False
        early = self._pacing_count() < 3
        delay = 0.12 if early else 0.06
        if self.started and now - self._primary_at <= 0.40:
            if n < 6:
                delay = 0.40
            elif (
                n > self._length["primary"]
                and self.started.get(self.latest["primary"]) == self._last_early
            ):
                delay = 0.06
        reserve = min(2, self.max_drafts // 2)
        if self.spent >= self.max_drafts - reserve or now - self._last_early < delay:
            return False
        if (
            not strong
            and state == "ambiguous"
            and self._unconfirmed
            and text.rstrip().endswith("?")
            and completion(identity(text)) == "fragment"
        ):
            if early:
                self._deferred.add(self.latest["local"])
            return False
        return True


POLICIES = {"current": Planner, "skip": SkipPrefix, "decoupled": Decoupled}


def replay(stream, policy, cap, lane_ms, *, acoustic=True):
    """Mirror draft_pacing. Track all intent lanes, including those at selection."""
    intent_starts = 0
    planner = policy(max_drafts=cap, max_speech=1, coordinate=True)
    pending, launched, intents = deque(), {}, set()
    starts = refused = local_four = intent_count = 0
    for event in stream:
        now, source, text = event.at, event.source, event.text
        # Abandoning a writer does not release its provider lane. Simulated
        # lanes expire at their own terminal times, even after a forced split.
        while pending and pending[0] <= now:
            pending.popleft()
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
                intent_starts += 1
            at, owner = launched.get(selected, (now, "end"))
        else:
            quiet = max(0, now - 50) if lane_ms and acoustic else 0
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
                intent_starts += 1
                pending.append(now + lane_ms)
    return Estimate(selected, at, owner, starts, refused, local_four), intent_starts


def replicate():
    p = ROOT / "development.csv"
    if sha(p) != BASELINE:
        raise ValueError("Original comparison changed")
    training, _ = collect()
    expected = {(cap, lane, *k) for k in training for cap, lane in SCENARIOS}
    with p.open(newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        cap, lane = int(row["cap"]), int(row["lane_ms"])
        key = row["run"], row["worker"], int(row["turn"])
        expected.remove((cap, lane, *key))
        stream, target = training[key]
        for name, policy in {**POLICIES, "confirm": ConfirmFragment}.items():
            result, n = replay(stream, policy, cap, lane)
            if (
                result.request != target
                or round(result.at, 6) != round(float(row[name + "_at"]), 6)
                or result.source != row[name + "_source"]
                or result.starts != int(row[name + "_starts"])
                or result.refused != int(row[name + "_refused"])
                or n != int(row[name + "_intents"])
            ):
                raise ValueError(f"Mismatched replay {key} {name}")
    if expected or len(rows) != 181 * len(SCENARIOS):
        raise ValueError("Original estimates missing")
    return len(rows)


def window(events, start, stop, origin):
    actual = [e for e in events if start <= e["ns"] < stop]
    finals = [e["text"] for e in actual if e["event"] == "final" and e.get("text")]
    ends = [e for e in actual if e["event"] == "selection"]
    if len(finals) != 1 or not ends or ends[-1]["text"] != finals[0]:
        return "ambiguous_final"
    if ends[-1].get("hint"):
        return "logged_hint"
    stream = list(offers(actual, origin))
    target = identity(finals[0])
    if replay(stream, Planner, 8, 0)[0].request != target:
        return "changed_evidence"
    launches = [e for e in actual if e["event"] == "draft_request"]
    split = max([e["ns"] for e in actual if e["event"] == "continuation"], default=start)
    match = [
        (e["ns"] - origin) / 1e6 for e in launches if e["ns"] >= split and identity(e["text"]) == target
    ]
    return stream, target, len(launches), match[0] if len(match) == 1 else None


def calls(index):
    folder = Path(f"runs/values-{index}-1")
    schedule = folder / "schedule.json"
    if sha(schedule) != STUDIES[index - 1]:
        raise ValueError("Different study")
    data = json.loads(schedule.read_text())
    verify(folder, data)
    transactions = [json.loads(s) for s in (folder / "blocks.jsonl").read_text().splitlines()]
    receipt_windows(data["order"], transactions, sha(schedule))
    sample, cover = {}, []
    for arm, top in data["plans"].items():
        path = folder / f"{folder.name}-{arm}"
        plan, journal = load_plan(path)
        if plan != top:
            raise ValueError("Nested plan changed")
        total = sum(len(x) for x in plan["calls"].values())
        counts = Counter()
        for record in journal:
            if record["state"] != "recorded":
                continue
            worker = record["label"]
            file = path / (worker + ".json")
            if (
                sha(file) != record["record_sha256"]
                or sha(file.with_suffix(".flac")) != record["audio_sha256"]
            ):
                raise ValueError("Recorded evidence changed")
            trial = json.loads(file.read_text())
            turns = trial["turns"]
            for i, t in enumerate(turns):
                start = t["ns"]
                stop = turns[i + 1]["ns"] if i + 1 < len(turns) else math.inf
                case = window(trial["events"], start, stop, start + round(t["end_ms"] * 1e6))
                if isinstance(case, str):
                    counts[case] += 1
                    continue
                key = arm, worker, i + 1
                if key in sample:
                    raise ValueError("Duplicate trial")
                sample[key] = case
                counts["eligible"] += 1
        cover.append(
            dict(
                script=index,
                arm=arm,
                offered=total,
                unrecorded=total - sum(counts.values()),
                **{
                    k: counts[k]
                    for k in ("ambiguous_final", "logged_hint", "changed_evidence", "eligible")
                },
            )
        )
    if sum(r["offered"] for r in cover) != 80:
        raise ValueError("Unexpected offer count")
    return sample, cover


def compare(index, cases, cap, lane, use_quiet):
    from statistics import median

    key = dict(script=index, cap=cap, lane_ms=lane, assumed_quiet=use_quiet, n=len(cases))
    rows = []
    for (arm, worker, turn), (stream, target, count, measured) in cases.items():
        row = dict(**key, arm=arm, worker=worker, turn=turn, observed_starts=count, observed_ms=measured)
        for name, policy in POLICIES.items():
            result, intent = replay(stream, policy, cap, lane, acoustic=use_quiet)
            if result.request != target:
                raise ValueError("Unmatched selection")
            row.update(
                {
                    name + "_ms": round(result.at, 6),
                    name + "_source": result.source,
                    name + "_starts": result.starts,
                    name + "_intents": intent,
                    name + "_refused": result.refused,
                }
            )
        rows.append(row)
    summary = []
    candidate = "decoupled"
    timing = [abs(r["current_ms"] - r["observed_ms"]) for r in rows if r["observed_ms"] is not None]
    for ref in ("current", "skip"):
        deltas = [round(r[ref + "_ms"] - r[candidate + "_ms"], 6) for r in rows]
        stats = dict(**key, reference=ref)
        for label, name in (("control", ref), ("candidate", candidate)):
            for field in ("starts", "intents", "refused"):
                stats[label + "_" + field] = sum(r[name + "_" + field] for r in rows)
            stats[label + "_early"] = sum(r[name + "_ms"] < 0 for r in rows)
            stats[label + "_early120"] = sum(r[name + "_ms"] < -120 for r in rows)
        stats.update(
            earlier=sum(t > 0 for t in deltas),
            later=sum(t < 0 for t in deltas),
            earlier75=sum(t >= 75 for t in deltas),
            later75=sum(t <= -75 for t in deltas),
            max_delay_ms=max(0, -min(deltas)),
            max_gain_ms=max(0, max(deltas)),
            fewer=sum(r[ref + "_starts"] > r[candidate + "_starts"] for r in rows),
            more=sum(r[ref + "_starts"] < r[candidate + "_starts"] for r in rows),
            same_as_observed=sum(r["current_starts"] == r["observed_starts"] for r in rows),
            actual_starts=sum(r["observed_starts"] for r in rows),
            measured=len(timing),
            time_agrees_10ms=sum(t <= 10 for t in timing),
            time_agrees_75ms=sum(t <= 75 for t in timing),
            timing_abs_median=round(median(timing), 2) if timing else None,
        )
        summary.append(stats)
    return summary, rows


def main(dest):
    import zipfile

    from bench.development import sheet

    methods = [
        Path("bench", name + ".py")
        for name in (
            "frugal_transfer",
            "draft_admission",
            "draft_pacing",
            "prefix_replay",
            "trial",
            "seal",
            "outcomes",
        )
    ] + [Path("workers/turn_policy.py"), ROOT / "PROTOCOL.md"]
    hashes = {str(p): sha(p) for p in methods}
    dest.mkdir(exist_ok=False, parents=True)
    (dest / "inputs.json").write_text(
        json.dumps(
            dict(
                sources=hashes,
                original=BASELINE,
                schedules=STUDIES,
                scenarios=SCENARIOS,
            ),
            indent=2,
        )
        + "\n"
    )
    with zipfile.ZipFile(dest / "method.zip", "x", compression=zipfile.ZIP_DEFLATED) as z:
        for p in methods:
            z.write(p)
    print("Replicated", replicate())
    coverage, rows, totals = [], [], []
    for index in (1, 2):
        sample, info = calls(index)
        coverage.extend(info)
        for cap, lane, quiet in [*((a, b, bool(b)) for a, b in SCENARIOS), (8, 350, False)]:
            summary, estimates = compare(index, sample, cap, lane, quiet)
            rows += estimates
            totals += summary
            if cap == 8 and lane == 350:
                print(summary[0], flush=True)
    if any(sha(p) != hashes[str(p)] for p in methods):
        raise ValueError("Implementation changed")
    sheet(dest / "coverage.csv", coverage)
    sheet(dest / "summary.csv", totals)
    sheet(dest / "paired.csv", rows)


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dest", type=Path)
    main(p.parse_args().dest)
