"""Causal extension of a primary prefix from a genuine local question.

Bench only. Do not feed a proposed merge to the transcript, evidence, intent
classifier, endpoint or audio selection. The request must subsequently match
the full final including capitalization, corrections and all hearing hints.
"""

import argparse
from pathlib import Path

from bench.development import sheet
from bench.draft_admission import SkipPrefix
from bench.draft_pacing import SCENARIOS, collect, replay
from workers.turn_policy import Planner, completion, identity


def extension(primary, local):
    if not primary or not local or max(len(primary), len(local)) > 4096:
        return None
    if not local.rstrip().endswith("?") or any(c in primary + local for c in "{}[]"):
        return None
    a, b = identity(primary).split(), identity(local).split()
    if not (2 <= len(a) <= 120 and 3 <= len(b) <= 120):
        return None

    def unique(seq, anchor):
        return sum(seq[i : i + len(anchor)] == anchor for i in range(len(seq) - len(anchor) + 1)) == 1

    options = set()
    for width in (1, 2):
        stop = len(b) - width
        k = 0
        while k < min(stop, len(a)) and a[-1 - k] == b[stop - 1 - k]:
            k += 1
        if k < 2 or not unique(a, a[-k:]) or not unique(b, a[-k:]):
            continue
        joined = a + b[stop:]
        if joined != b and 4 <= len(joined) <= 120:
            options.add(" ".join(joined))
    if len(options) == 1:
        text = options.pop()
        if len(text) <= 4096:
            return text
    return None


class Extend:
    # Redirect a ticket only on admission. In the second comparison a
    # longer merged hypothesis can also apply for an unclaimed ticket.
    allow_new = False
    age = 0.4

    def observe(self, text, source, now, **evidence):
        before = self.spent
        result = super().observe(text, source, now, **evidence)
        if source != "local" or now - self._primary_at > self.age or evidence.get("quiet", 0) >= 80:
            return result
        if self._primary_text != self.latest.get("primary") or self.latest.get("local") != identity(
            text
        ):
            return result
        redirect = bool(result and before < self.spent)
        if not redirect and (result or not self.allow_new):
            return result
        candidate = extension(self._primary_text, text)
        if not candidate or candidate in self.started or completion(candidate + "?") != "direct":
            return result
        if self.final(candidate) != candidate or self.spent > self.max_drafts - 2:
            return result
        if redirect:
            # Never treat a generated proposal as independent evidence.
            self.voicing.discard(result[0])
            del self.started[result[0]]
        else:
            if self.spent >= self.max_drafts - 2 or now - self._last_early < 0.12:
                return result
            self.spent += 1
            self._prior_early, self._last_early = self._last_early, now
        self.started[candidate] = now
        return candidate, False


class Replace(Extend, Planner):
    pass


class ReplaceSkip(Extend, SkipPrefix):
    pass


class Additional(Extend, SkipPrefix):
    allow_new = True


class Longer(Additional):
    age = 0.8


class Growth(Additional):
    suppress = False

    def observe(self, text, source, now, **evidence):
        previous = self._length.get("local", 0)
        before = self.spent
        result = super().observe(text, source, now, **evidence)
        if source != "local" or now - self._primary_at > 0.4 or evidence.get("quiet", 0) >= 80:
            return result
        key = identity(text)
        if self._primary_text != self.latest.get("primary") or self.latest.get("local") != key:
            return result
        a = (self._primary_text or "").split()
        b = key.split()
        extended = len(a) >= 3 and len(b) > len(a) and a[:-1] == b[: len(a) - 1]
        if result or key in self.started:
            if self.suppress and result and result[0] == key and before < self.spent and not extended:
                self.refused(key)
                self.voicing.discard(key)
                return None
            return result
        if (
            self.spent >= self.max_drafts - 2
            or not text.rstrip().endswith((".", "?", "!"))
            or not extended
            or len(b) != len(a) + 1
            or len(b) <= previous
            or completion(text) == "fragment"
            or now - self._last_early < (0.12 if self.spent < 3 else 0.06)
        ):
            return None
        self.spent += 1
        self._prior_early, self._last_early = self._last_early, now
        self.started[key] = now
        return key, False


class Conservative(Growth):
    suppress = True


def compare(cases, cap, lane):
    reference = {}
    for policy in (Planner, SkipPrefix, Replace, ReplaceSkip, Additional, Longer, Growth, Conservative):
        for key, (stream, target) in cases.items():
            value = replay(stream, policy, cap, lane)
            if value.request != target:
                raise ValueError("Changed primary prompt")
            if policy is Planner:
                reference[key] = value
            old = reference[key]
            yield dict(
                cap=cap,
                lane_ms=lane,
                policy=policy.__name__,
                run=key[0],
                worker=key[1],
                turn=key[2],
                starts=value.starts,
                refused=value.refused,
                before_ms=round(old.at, 3),
                after_ms=round(value.at, 3),
                difference_ms=round(value.at - old.at, 3),
                earlier75=int(value.at + 75 <= old.at),
                later75=int(old.at + 75 <= value.at),
                by_minus200=int(value.at < -200),
                by_minus120=int(value.at < -120),
                before_end=int(value.at < 0),
            )


def study(folder, short):
    cases, coverage = collect()
    folder.mkdir(exist_ok=True, parents=True)
    summaries = []
    changes = []
    for cap, lane in [(8, 350)] if short else SCENARIOS:
        items = list(compare(cases, cap, lane))
        changes.extend(r for r in items if r["difference_ms"])
        for name in dict.fromkeys(r["policy"] for r in items):
            subset = [r for r in items if r["policy"] == name]
            summaries.append(
                dict(
                    cap=cap,
                    lane_ms=lane,
                    policy=name,
                    n=len(subset),
                    **{
                        key: sum(r[key] for r in subset)
                        for key in (
                            "starts",
                            "refused",
                            "earlier75",
                            "later75",
                            "by_minus200",
                            "by_minus120",
                            "before_end",
                        )
                    },
                )
            )
        print(cap, lane, len(items), flush=True)
    sheet(folder / "summary.csv", summaries)
    sheet(folder / "changes.csv", changes)
    sheet(folder / "sources.csv", coverage)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--short", action="store_true")
    args = parser.parse_args()
    study(args.out, args.short)
