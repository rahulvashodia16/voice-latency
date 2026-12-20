"""How late was the synthesis terminal received on an already recorded opening?

A clean permit receipt can include a provider error, and a late acknowledgement
need not mean a late audio packet. This is a scheduling bound only. Preserve
all observed caller outcomes including failures, unresolved joins and silence.
"""

import argparse
import json
import math
import statistics
from pathlib import Path

from bench.development import sheet
from bench.trial import sha


def gap(a, b):
    return round((a["ns"] - b["ns"]) / 1e6, 3)


def exposure(events, start, stop):
    block = [e for e in events if start <= e["ns"] < stop]
    release = next((e for e in block if e["event"] == "release"), None)
    if not release:
        return {"state": "no_release"}
    phrase = release["text"]
    binding = [
        i for i, e in enumerate(block) if e["event"] == "synthesis_input" and e.get("text") == phrase
    ]
    if len(binding) != 1:
        return {"state": "nonunique_submission"}
    (i,) = binding
    if (
        not i
        or block[i - 1].get("event") != "permit_begin"
        or block[i - 1].get("provider") != "elevenlabs"
    ):
        return {"state": "no_binding"}
    permit = block[i - 1]["permit"]

    def matches(kind):
        return [
            e
            for e in events
            if e["event"] == kind and e.get("permit") == permit and e.get("provider") == "elevenlabs"
        ]

    sent, end = matches("provider_sent"), matches("permit_end")
    if (
        len(matches("permit_begin")) != 1
        or len(sent) != 1
        or len(end) != 1
        or not end[0].get("certain")
        or not block[i]["ns"] <= sent[0]["ns"] < end[0]["ns"]
    ):
        return {"state": "unresolved"}
    first = [e for e in block if e["event"] == "prepared_pcm" and e.get("text") == phrase]
    if len(first) != 1 or first[0]["ns"] < block[i]["ns"]:
        return {"state": "no_unique_ready"}
    (ready,) = first
    (finish,) = end
    # Actual speech admission starts no sooner than both release and ready.
    # Do not award time for a receipt observed before a consumer was scheduled.
    extra = max(0.0, min(gap(finish, ready), gap(finish, release)))
    return dict(
        state="matched",
        chars=len(phrase),
        sent_to_finish_ms=gap(finish, sent[0]),
        first_to_finish_ms=gap(finish, ready),
        release_to_finish_ms=gap(finish, release),
        unhidden_ms=extra,
        past_next_start=finish["ns"] >= stop,
    )


def collect(folder, report, inputs):
    for name in ("schedule.json", "source.zip"):
        p = folder / name
        inputs[str(p)] = sha(p)
    meta = json.loads((report / "summary.json").read_text())
    if (
        meta["schedule_sha256"] != inputs[str(folder / "schedule.json")]
        or meta["source_sha256"] != inputs[str(folder / "source.zip")]
    ):
        raise ValueError("Source or schedule changed")
    for name in ("turns.json", "summary.json"):
        inputs[str(report / name)] = sha(report / name)
    logs = {}
    for row in json.loads((report / "turns.json").read_text()):
        if row["arm"] == "phonon":
            continue
        detail = {"state": "not_recorded"}
        if row["recorded"]:
            p = folder / row["run"] / (row["label"] + ".json")
            if p not in logs:
                inputs[str(p)] = sha(p)
                logs[p] = json.loads(p.read_text())
            call = logs[p]
            j = row["index"] - 1
            turns = call["turns"]
            if call["recording_sha256"] != row["recording"] or turns[j]["file"] != row["file"]:
                raise ValueError("Different recording")
            stop = turns[j + 1]["ns"] if j + 1 < len(turns) else math.inf
            detail = exposure(call["events"], turns[j]["ns"], stop)
        basic = {k: row[k] for k in ("uid", "run", "arm", "worker", "index", "ms", "correct", "success")}
        risk = None
        if basic["success"] and detail["state"] == "matched":
            risk = basic["ms"] + detail["unhidden_ms"] >= 500
        yield {**basic, **detail, "possible_loss": risk}


def summary(name, rows):
    joined = [r for r in rows if r["state"] == "matched"]
    delta = sorted(r["unhidden_ms"] for r in joined)
    return dict(
        group=name,
        offers=len(rows),
        matched=len(joined),
        hits=sum(r["success"] for r in rows),
        matched_hits=sum(r["success"] for r in joined),
        median_exposed_ms=round(statistics.median(delta), 3) if delta else None,
        p95_exposed_ms=delta[math.ceil(0.95 * len(delta)) - 1] if delta else None,
        max_exposed_ms=delta[-1] if delta else None,
        positive=sum(x > 0 for x in delta),
        over_second=sum(x >= 1000 for x in delta),
        past_next_start=sum(r["past_next_start"] for r in joined),
        potential_losses=sum(r["possible_loss"] is True for r in joined),
    )


def main(reports, dest):
    inputs = {"bench/tail_exposure.py": sha(Path(__file__))}
    rows = [r for p in reports for r in collect(Path("runs") / p.name, p, inputs)]
    if len(rows) != len({r["uid"] for r in rows}):
        raise ValueError("Duplicate records")
    groups = [summary("all", rows)]
    for field in ("arm", "worker", "run"):
        for k in sorted({r[field] for r in rows}):
            groups.append(summary(k, [r for r in rows if r[field] == k]))
    dest.mkdir(parents=True, exist_ok=False)
    columns = list(dict.fromkeys(k for r in rows for k in r))
    sheet(dest / "per-offer.csv", [{k: r.get(k) for k in columns} for r in rows])
    sheet(dest / "summary.csv", groups)
    (dest / "sources.json").write_text(json.dumps(inputs, indent=2, sort_keys=True) + "\n")
    print(groups[0])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dest", type=Path)
    p.add_argument("reports", type=Path, nargs="+")
    main(**vars(p.parse_args()))
