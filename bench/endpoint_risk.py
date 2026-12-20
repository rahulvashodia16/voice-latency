"""Describe manual-end requests and later continuation in recorded calls.

The replay checks eligibility at the recorded instant only. It cannot say what
the primary recognizer would do on longer input or how much later it would end.
"""

import argparse
import json
from collections import Counter
from pathlib import Path

from bench.development import sheet
from bench.trial import load_plan, sha
from workers.cloud import PAUSE


def decisions(trace, threshold):
    current = None
    for i, e in enumerate(trace):
        kind = e["event"]
        if kind in ("speech_start", "continuation", "resumed", "confirmed"):
            current = None
        if kind in ("proposal", "raw_interim"):
            current = e
        if kind != "manual_end_requested":
            continue
        after = []
        for item in trace[i + 1 :]:
            if item["event"] in ("manual_end_requested", "speech_start"):
                break
            after.append(item)
            if item["event"] in ("continuation", "confirmed", "endpoint_abandoned"):
                break
        triggers = [a for a in after if a["event"] == "flux_trigger"]
        status = next(
            (
                ev["event"]
                for ev in after
                if ev["event"] in ("continuation", "confirmed", "endpoint_abandoned")
            ),
            "unconfirmed",
        )
        right = e.get("covered_ms")
        stop = e.get("last_sound_ms")
        context = right - stop if right is not None and stop is not None else None
        quiet = e.get("quiet_ms")
        # A loan against the network roundtrip is backed only by known right context.
        hold = (
            max(0, threshold - max(0, context) - quiet)
            if context is not None and quiet is not None
            else None
        )
        yield dict(
            position=i,
            status=status,
            mode=triggers[0].get("trigger") if triggers else None,
            decision_quiet=quiet,
            decoded_tail=context,
            threshold=threshold,
            shortfall=hold,
            confidence=current.get("confidence") if current else None,
            eager_event=current["event"] == "proposal" if current else None,
            prior_age_ms=round((e["ns"] - current["ns"]) / 1e6, 3) if current else None,
            trigger_wait_ms=round((triggers[0]["ns"] - e["ns"]) / 1e6, 3) if triggers else None,
        )


def inspect(folder):
    plan, events = load_plan(folder)
    threshold = PAUSE[plan["settings"]["eagerness"]]
    for item in events:
        if item["state"] != "recorded":
            continue
        path = folder / (item["label"] + ".json")
        if sha(path) != item["record_sha256"]:
            raise ValueError("Changed event log")
        trace = json.loads(path.read_text())["events"]
        for row in decisions(trace, threshold):
            yield dict(run=folder.name, label=item["label"], **row)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("runs", nargs="+", type=Path)
    args = parser.parse_args()
    if len(set(p.resolve() for p in args.runs)) != len(args.runs):
        parser.error("Repeated input")
    rows = [row for path in args.runs for row in inspect(path)]
    sheet(args.output, rows)
    print(Counter((r["status"], r["shortfall"] is not None and r["shortfall"] > 0) for r in rows))
