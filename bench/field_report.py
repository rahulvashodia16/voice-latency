"""Audit the independent decoder history challenge and blind identical hypotheses together."""

import argparse
import hashlib
import json
import statistics
from collections import defaultdict
from pathlib import Path

from bench.context_probe import plan, samples
from bench.development import sheet
from bench.transcription import edits, words
from bench.trial import sha


def capture(folder, run):
    data = json.loads((folder / "plan.json").read_text())
    samples(folder, data)
    schedule = json.loads((run / "schedule.json").read_text())
    if schedule["source"] != sha(folder / "plan.json") or schedule["order"] != plan(
        data["items"], schedule["seed"]
    ):
        raise ValueError("Changed inputs or incomplete experimental design")
    logs = [json.loads(line) for line in (run / "records.jsonl").read_text().splitlines()]
    seen = set()
    responses = {}
    for event in logs:
        i = event["ordinal"]
        if schedule["order"][i] != {k: event[k] for k in ("index", "mode")}:
            raise ValueError("Probe order changed")
        if event["state"] == "started":
            if i in seen or len(seen) != i:
                raise ValueError("Duplicate or reordered probe")
            seen.add(i)
        elif i in seen and i not in responses and event["state"] in {"recorded", "failed"}:
            responses[i] = event
        else:
            raise ValueError("Unmatched recognition response")
    if len(seen) != len(schedule["order"]):
        raise ValueError("Trials have not finished")
    for i, job in enumerate(schedule["order"]):
        record = responses.get(i, {})
        spot = data["items"][job["index"]]
        mode = job["mode"]
        stages = record.get("events", [])

        def finals(phases, stages=stages):
            return [e for e in stages if e["phase"] in phases and e["kind"] == "EndOfTurn" and e["text"]]

        target = finals({"target", "drain"})
        before = finals({"prior", "transition"})
        heard = " ".join(e["text"] for e in target)
        old = " ".join(e["text"] for e in before)
        uid = hashlib.sha256(json.dumps([spot["text"], heard]).encode()).hexdigest()[:16]
        ack = record.get("ack", [])
        valid = record.get("state") == "recorded"
        valid &= len(record.get("connections", [])) == (2 if mode == "reconnect" else 1)
        expected = []
        if mode in {"retained", "cleared"}:
            expected = [spot["stale"], spot["stale"] if mode == "retained" else []]
        if mode == "vocabulary":
            expected = [data["vocabulary"]]
        valid &= [a["active"] for a in ack] == expected and all(
            a["kind"] == "ConfigureSuccess" and a["redacted"] for a in ack
        )
        wait = None
        if target and target[-1]["phase"] == "target":
            # Playback includes exactly 320 ms leading silence, with no trailing
            # source padding. This is an ASR diagnostic, never a call latency.
            import soundfile as sf

            wait = round(target[-1]["ms"] - 320 - 1000 * sf.info(folder / spot["target"]).duration, 2)
        models = sorted({x["name"] for link in record.get("connections", []) for x in link})
        yield dict(
            uid=uid,
            mode=mode,
            region=schedule["region"],
            ordinal=i,
            index=job["index"],
            models=models,
            field=spot["field"],
            voice=spot["voice"],
            expected=spot["new"],
            previous=spot["old"],
            prior=old,
            question=spot["text"],
            heard=heard,
            target_digest=data["hashes"][spot["target"]],
            admitted=bool(valid),
            status=record.get("state", "incomplete"),
            words=len(words(spot["text"])),
            word_edits=edits(words(spot["text"]), words(heard)),
            prior_ends=len(before),
            ends=len(target),
            acknowledged=len(ack),
            end_ms=wait,
            slip=record.get("target_slip"),
        )


def summarize(groups):
    for key, group in sorted(groups.items()):
        region, family, mode = key
        end = [row["end_ms"] for row in group if row["end_ms"] is not None]
        slip = [row["slip"] for row in group if row["slip"] is not None]
        yield dict(
            region=region,
            family=family,
            mode=mode,
            n=len(group),
            transcripts_exact=sum(not r["word_edits"] for r in group),
            recognized=sum(r["field_rating"] == "target" for r in group),
            usable=sum(r["usable"] for r in group),
            obsolete=sum(r["field_rating"] == "old" for r in group),
            missing=sum(r["ends"] == 0 for r in group),
            split=sum(r["ends"] > 1 for r in group),
            failed=sum(not r["admitted"] for r in group),
            prior_unconfirmed=sum(r["mode"] != "fresh" and r["prior_ends"] != 1 for r in group),
            timed=len(end),
            end_p50=round(statistics.median(end), 1) if end else None,
            peak_slip=max(slip) if slip else None,
        )


def contrasts(rows):
    grouped = defaultdict(dict)
    for row in rows:
        family = "name" if row["field"].startswith("station") else "modifier"
        grouped[(row["region"], family, row["mode"])][row["index"]] = row
    for (region, family, mode), group in sorted(grouped.items()):
        if mode == "conflict":
            continue
        ref = grouped[region, family, "retained" if mode == "cleared" else "conflict"]
        if group.keys() != ref.keys():
            raise ValueError("Unpaired comparison")
        changes = [int(group[k]["usable"]) - int(ref[k]["usable"]) for k in group]
        yield dict(
            region=region,
            family=family,
            reference="retained" if mode == "cleared" else "conflict",
            alternative=mode,
            offered=len(changes),
            wins=changes.count(1),
            losses=changes.count(-1),
            ties=changes.count(0),
        )


def process(folder, run, out, join=False):
    records = list(capture(folder, run))
    blind = {r["uid"]: {k: r[k] for k in ("question", "expected", "previous", "heard")} for r in records}
    file = out / "blind.json"
    if not join:
        out.mkdir(parents=True, exist_ok=False)
        with file.open("x") as stream:
            json.dump(blind, stream, sort_keys=True, indent=2)
        print(len(records), "attempts", len(blind), "distinct transcript pairs")
        return
    ratings = json.loads((out / "rated.json").read_text())
    if blind != json.loads(file.read_text()) or ratings.keys() != blind.keys():
        raise ValueError("Unmatched field review")
    group = defaultdict(list)
    for r in records:
        verdict = ratings[r["uid"]]
        if verdict["field"] not in {"target", "old", "neither"} or not verdict["note"]:
            raise ValueError("Incomplete review")
        r["field_rating"] = verdict["field"]
        r["note"] = verdict["note"]
        r["usable"] = bool(r["admitted"] and verdict["field"] == "target" and r["ends"] == 1)
        family = "name" if r["field"].startswith("station") else "modifier"
        group[(r["region"], family, r["mode"])].append(r)
    sheet(out / "trials.csv", records)
    sheet(out / "summary.csv", list(summarize(group)))
    sheet(out / "contrasts.csv", list(contrasts(records)))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("folder", "run", "out"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--join", action="store_true")
    process(**vars(cli.parse_args()))
