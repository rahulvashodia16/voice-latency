"""Development simulation of exact one-word leads sharing the existing draft pool.

No requests are sent here. A prediction can save text time only after a
separate selection, including its evidence, confirms the entire request.
"""

import argparse
from pathlib import Path

from bench.development import sheet
from bench.draft_pacing import Offer, replay
from bench.word_lead import eligible, examples, key, load, proposed, schedule
from workers.turn_policy import Planner, identity


class Proposals:
    def __init__(self, notes, predictions, cap, spare):
        self.notes = notes
        self.predictions = predictions
        self.cap = cap
        self.spare = spare
        self.admitted = self.rejected = 0
        self.attempts = 0

    def admit(self, text, at, planner, occupied):
        # Reserve two real revisions. Charge the private writer, but never
        # advance the recognition pacing clock or feed it into evidence.
        if (
            self.admitted >= self.cap
            or occupied >= 4 - self.spare
            or planner.spent >= planner.max_drafts - 2
            or text in planner.started
        ):
            self.rejected += 1
            return False
        self.admitted += 1
        planner.started[text] = at / 1000
        planner.spent += 1
        return True

    def events(self, stream):
        seen = set()
        active = last = None
        closed = False
        busy = -float("inf")
        for event in stream:
            # A clock that reaches the same time as new audio gives the new
            # audio priority. An abandoned local request still costs its time.
            if active and busy < event.at:
                if active not in seen:
                    yield Offer(busy, "prediction", active)
                active = None
            if event.source in ("split", "resume", "end"):
                active = last = None
                if event.source == "split":
                    seen.clear()
                    closed = False
                elif event.source == "end":
                    closed = True
                yield event
                continue
            yield event
            text = identity(event.text)
            if text == last or closed:
                continue
            last, active = text, None
            if text in seen:
                continue
            seen.add(text)
            if event.at < busy or self.admitted >= self.cap or not eligible(text):
                continue
            rec = self.predictions[key(self.notes, text)]
            busy = event.at + rec["elapsed"]
            self.attempts += 1
            active = proposed(text, rec["delta"])


def simulate(row, responses, lane, cap, spare, *, baseline=None):
    baseline = baseline or replay(row.stream, Planner, 8, lane)
    proposals = Proposals(row.notes, responses, cap, spare)
    trial = replay(proposals.events(row.stream), Planner, 8, lane, private=proposals)
    if trial.request != baseline.request:
        raise ValueError("A prediction changed the selected request")
    return dict(
        source=row.source,
        run=row.run,
        label=row.label,
        turn=row.turn,
        lane_ms=lane,
        cap=cap,
        spare=spare,
        local_requests=proposals.attempts,
        predicted=proposals.admitted,
        rejected=proposals.rejected,
        used=int(trial.source == "prediction"),
        baseline_starts=baseline.starts,
        starts=trial.starts,
        baseline_refused=baseline.refused,
        refused=trial.refused,
        baseline_ms=round(baseline.at, 3),
        estimate_ms=round(trial.at, 3),
        gain_ms=round(baseline.at - trial.at, 3),
    )


def compare(cases, responses, out):
    details, summary = [], []
    for source in sorted({case.source for case in cases}):
        for lane in (0, 350, 550, 800, 1000):
            panel = [
                (row, replay(row.stream, Planner, 8, lane)) for row in cases if row.source == source
            ]
            for cap in (1, 2):
                for spare in (0, 1, 2):
                    rows = [
                        simulate(row, responses, lane, cap, spare, baseline=baseline)
                        for row, baseline in panel
                    ]
                    details.extend(rows)
                    summary.append(
                        dict(
                            source=source,
                            lane_ms=lane,
                            cap=cap,
                            spare=spare,
                            n=len(rows),
                            **{
                                field: sum(r[field] for r in rows)
                                for field in (
                                    "local_requests",
                                    "predicted",
                                    "rejected",
                                    "used",
                                    "baseline_starts",
                                    "starts",
                                    "baseline_refused",
                                    "refused",
                                )
                            },
                            earlier=sum(r["gain_ms"] > 0 for r in rows),
                            later=sum(r["gain_ms"] < 0 for r in rows),
                            earlier75=sum(r["gain_ms"] >= 75 for r in rows),
                            later75=sum(r["gain_ms"] <= -75 for r in rows),
                            before200=sum(r["baseline_ms"] < -200 for r in rows),
                            new_before200=sum(r["estimate_ms"] < -200 for r in rows),
                            before_end=sum(r["baseline_ms"] < 0 for r in rows),
                            new_before_end=sum(r["estimate_ms"] < 0 for r in rows),
                        )
                    )
    out.mkdir(parents=True, exist_ok=True)
    sheet(out / "pressure.csv", summary)
    sheet(out / "pressure-turns.csv", details)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    cases, _ = examples()
    compare(cases, load(schedule(cases), args.folder), args.out)
