"""Development replay of a private admission policy. No worker imports this file.

Candidates can only suppress or expedite revisable text drafts. The primary
transcript and endpoint, reserved drafts for corrections, final selection,
voice authorization and concurrency limits stay unchanged. See draft_pacing
for assumptions and exclusions.
"""

import argparse
from pathlib import Path

from bench.development import sheet
from bench.draft_pacing import collect, replay
from workers.turn_policy import Planner, completion, identity


class SkipPrefix(Planner):
    """Do not issue a primary prefix already superseded by more speech."""

    def _worth_starting(self, source, now, n, segment, confidence, strong, state, text):
        if source == "primary" and confidence < 0.30 and now - self._local_at < 0.40:
            local = self.latest.get("local", "")
            if local.startswith(identity(text) + " "):
                return False
        return super()._worth_starting(source, now, n, segment, confidence, strong, state, text)


class PaceChanges(Planner):
    """Limit rapid runs of weak revisions using the length of the live hypothesis."""

    def _worth_starting(self, source, now, n, segment, confidence, strong, state, text):
        if (
            source == "local"
            and not strong
            and self.spent
            and now - self._last_early < 0.4
            and n < self.spent + 4
        ):
            return False
        return super()._worth_starting(source, now, n, segment, confidence, strong, state, text)


class Conserve(SkipPrefix, PaceChanges):
    pass


class FirstThenPace(Planner):
    """After the first private text request pace weak changes while the primary is active."""

    def _worth_starting(self, source, now, n, segment, confidence, strong, state, text):
        if (
            source == "local"
            and not strong
            and self.spent
            and now - self._primary_at <= 0.4
            and now - self._last_early < 0.25
        ):
            return False
        return super()._worth_starting(source, now, n, segment, confidence, strong, state, text)


class PacePrefixes(SkipPrefix, FirstThenPace):
    pass


class Corroborated(Planner):
    """Consider one extra text-only draft on agreement up to a new final word.

    If the two reserved places are all that remain, one may fund a private
    continuation supported by both decoders. One always remains reserved,
    even for a lengthening series. Selection still bypasses the draft cap.
    No new voice or classification permission is created.
    """

    def observe(self, text, source, now, **evidence):
        proposal = super().observe(text, source, now, **evidence)
        if proposal or source != "local":
            return proposal
        if (
            self.max_drafts < 6
            or self.spent != self.max_drafts - 2
            or now - self._primary_at > 0.40
            or now - self._last_early < 0.06
            or not text.rstrip().endswith("?")
            or completion(text) != "direct"
            or self._length["local"] < 4
            or (evidence.get("segment") or 0) < 3
        ):
            return None
        key = self.latest["local"]
        primary = self.latest.get("primary")
        if key in self.started or key != identity(text) or not primary or primary != self._primary_text:
            return None
        if key.rpartition(" ")[0] != primary:
            return None
        self._prior_early, self._last_early = self._last_early, now
        self.spent += 1
        self.started[key] = now
        return key, False


class SkipAndConfirm(SkipPrefix, Corroborated):
    pass


POLICIES = {
    "current": Planner,
    "skip": SkipPrefix,
    "pace": PaceChanges,
    "both": Conserve,
    "slow": FirstThenPace,
    "skip_slow": PacePrefixes,
    "one_more_word": Corroborated,
    "skip_and_one": SkipAndConfirm,
}


def compare(cases, cap, lane):
    rows, details = [], []
    reference = {}
    for name, policy in POLICIES.items():
        trial = {}
        for key, (stream, target) in cases.items():
            v = replay(stream, policy, cap, lane)
            if v.request != target:
                raise ValueError("Different final request")
            trial[key] = v
        if policy is Planner:
            reference = trial
        gains = [reference[k].at - v.at for k, v in trial.items()]
        rows.append(
            dict(
                cap=cap,
                lane_ms=lane,
                policy=name,
                n=len(trial),
                starts=sum(v.starts for v in trial.values()),
                refused=sum(v.refused for v in trial.values()),
                by_minus120=sum(v.at < -120 for v in trial.values()),
                before_end=sum(v.at < 0 for v in trial.values()),
                earlier75=sum(d >= 75 for d in gains),
                later75=sum(d <= -75 for d in gains),
                earlier_count=sum(d > 0 for d in gains),
                later_count=sum(d < 0 for d in gains),
            )
        )
        for key, v in trial.items():
            base = reference[key]
            if v.starts == base.starts and v.at == base.at and v.refused == base.refused:
                continue
            details.append(
                dict(
                    cap=cap,
                    lane_ms=lane,
                    policy=name,
                    run=key[0],
                    worker=key[1],
                    turn=key[2],
                    base_starts=base.starts,
                    candidate_starts=v.starts,
                    base_ms=round(base.at, 3),
                    candidate_ms=round(v.at, 3),
                    base_refused=base.refused,
                    candidate_refused=v.refused,
                )
            )
    return rows, details


def report(out):
    cases, coverage = collect()
    out.mkdir(parents=True, exist_ok=False)
    rows, changes = [], []
    for cap, lane in ((8, 350), (8, 800), (8, 0), (8, 550), (8, 1000), (6, 350), (4, 350)):
        results, turns = compare(cases, cap, lane)
        rows.extend(results)
        changes.extend(turns)
        print(
            cap,
            lane,
            [
                (r["policy"], r["starts"], r["before_end"], r["earlier75"], r["later75"])
                for r in results
                if r["policy"] in ("current", "skip", "one_more_word", "skip_and_one")
            ],
            flush=True,
        )
    sheet(out / "scenarios.csv", rows)
    sheet(out / "changes.csv", changes)
    sheet(out / "coverage.csv", coverage)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    report(cli.parse_args().out)
