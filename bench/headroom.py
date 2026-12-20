"""Static time budgets for late, otherwise acceptable replies. No simulated scores.

Hold the observed time of voice submission, permission, and residual delivery
fixed. Allow every delay from the later of permission or submission through
first release / prepared audio to disappear. Even a real zero-duration voice
engine would still incur some of those delays. This optimistic diagnostic
cannot measure saved time or establish a release win.
"""

import argparse
import csv
import json
import statistics
from collections import defaultdict
from pathlib import Path

from bench.development import sheet


def milliseconds(row, key):
    if row.get(key) is None or row.get(key) == "":
        return None
    return float(row[key])


def diagnostic(row, original):
    if any(str(original[k]) != str(row[k]) for k in ("uid", "worker", "arm", "index")):
        raise ValueError("Wrong arm or call identity")
    result = dict(
        uid=row["uid"], arm=row["arm"], worker=row["worker"], index=row["index"], outcome=row["outcome"]
    )
    if row["outcome"] != "useful_late":
        return dict(**result, screen="outside_subset")
    if not original["correct"] or original["success"]:
        raise ValueError("Incorrect classification")
    gap = milliseconds(row, "caller_ms")
    if gap is None or gap != original["ms"] or gap < 500:
        raise ValueError("Uncertain origin for late response")
    keys = ("release", "voice", "voice_wait", "permission", "return_residual")
    if any(milliseconds(row, k) is None for k in keys):
        return dict(**result, screen="insufficient_trace")
    release, voice, wait, permission, residual = (milliseconds(row, k) for k in keys)
    if wait < 0:
        return dict(**result, screen="ambiguous_audio_order")
    if abs(gap - max(release, voice) - residual) > 0.003:
        raise ValueError("Inconsistent clock adjustment")
    sent = voice - wait
    if max(release, voice) + 0.003 < permission:
        return dict(**result, screen="ambiguous_release_order")
    # Preserve a timing margin for rounded trace positions. For a useful
    # reply already at 500 ms, the required improvement must exceed zero.
    limit = 500 - residual
    earliest = max(sent, permission)
    slack = round(limit - earliest, 3)
    if abs(slack) < 0.01:
        status = "rounding_boundary"
    elif slack > 0:
        status = "positive_budget"
    elif min(sent, permission) >= limit:
        status = "both_too_late"
    elif sent >= limit:
        status = "submission_too_late"
    else:
        status = "permission_too_late"
    return dict(
        **result,
        screen=status,
        received=gap,
        needed_more_than=round(gap - 500, 3),
        voice_ms=voice,
        submit_ms=round(sent, 3),
        permission_ms=permission,
        held=row.get("held"),
        measured_voice_wait=wait,
        residual=residual,
        ms_left_after_both=slack,
        earliest_if_all_free=round(earliest + residual, 3),
        # The actual gate interval can hide part of the voice delay.
        exposed_ms=round(max(0, voice - earliest), 3),
    )


def summarize(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r["arm"]].append(r)
    for arm, group in groups.items():
        late = [r for r in group if r["outcome"] == "useful_late"]
        judged = [r for r in late if "needed_more_than" in r]

        def median(field, items=judged):
            return round(statistics.median(x[field] for x in items), 2) if items else None

        def counts(label, items=late):
            return sum(r["screen"] == label for r in items)

        yield dict(
            arm=arm,
            offers=len(group),
            accepted_late=len(late),
            traced=len(judged),
            missing=len(late) - len(judged),
            positive_budget=counts("positive_budget"),
            permission_late=counts("permission_too_late"),
            submission_late=counts("submission_too_late"),
            both_late=counts("both_too_late"),
            rounding=counts("rounding_boundary"),
            gap_excess_median=median("needed_more_than"),
            voice_wait_median=median("measured_voice_wait"),
            exposed_median=median("exposed_ms"),
            slack_median=median("ms_left_after_both"),
            near_27=sum(
                r["needed_more_than"] < 27 and r["exposed_ms"] > r["needed_more_than"] + 0.01
                for r in judged
            ),
            near_100=sum(
                r["needed_more_than"] < 100 and r["exposed_ms"] > r["needed_more_than"] + 0.01
                for r in judged
            ),
        )


def inspect(report):
    turns = json.loads((report / "turns.json").read_text())
    keyed = {r["uid"]: r for r in turns}
    if len(turns) != len(keyed):
        raise ValueError("Duplicate offer")
    folder = report / "diagnostics"
    with (folder / "outcomes.csv").open(newline="") as stream:
        results = [diagnostic(row, keyed.pop(row["uid"])) for row in csv.DictReader(stream)]
    if keyed:
        raise ValueError("Missing offers")
    summary = list(summarize(results))
    sheet(folder / "budget.csv", results)
    sheet(folder / "budget-summary.csv", summary)
    for r in summary:
        print(
            r["arm"],
            r["accepted_late"],
            r["traced"],
            r["positive_budget"],
            r["submission_late"],
            r["permission_late"],
            r["both_late"],
            r["gap_excess_median"],
            r["exposed_median"],
            r["near_27"],
            r["near_100"],
        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("report", type=Path)
    inspect(cli.parse_args().report)
