"""Trace audible starts back to their contributing recognition, draft and audio events.

This tool never awards hits. Worker-clock diagnostics are in milliseconds
relative to the caller's nominal scheduling time plus marked speech length.
That approximation includes driver and clock skew. Only ms from the aligned
stereo recording is a caller latency. An anonymous opening can be shared
across prompts, so token/launch eligibility and spoken audio stay separate.
"""

import argparse
import json
import math
import statistics
from collections import Counter
from pathlib import Path

from bench.development import sheet
from bench.trial import load_plan, sha
from workers.turn_policy import identity


def ms(ns):
    return round(ns / 1_000_000, 3)


def baseline(a, b):
    return ms(a["ns"] - b["ns"]) if a and b else None


def trace(trial, number):
    t = trial["turns"][number]
    stop = trial["turns"][number + 1]["ns"] if number + 1 < len(trial["turns"]) else math.inf
    events = [e for e in trial["events"] if t["ns"] <= e["ns"] < stop]
    origin = t["ns"] + round(t["end_ms"] * 1e6)

    def position(e):
        return ms(e["ns"] - origin) if e else None

    def hits(name):
        return [e for e in events if e["event"] == name]

    releases = hits("release")
    # Preview startup precedes the first prompt. A failure persists across
    # turns, while a shutdown flush cannot affect an already released reply.
    cutoff = releases[0]["ns"] if releases else stop
    if shutdown := hits("input_stats"):
        cutoff = min(cutoff, shutdown[0]["ns"])
    preview = next(
        (
            e["event"]
            for e in reversed(trial["events"])
            if e["ns"] < cutoff
            and e["event"] in {"preview_connected", "preview_disconnected", "preview_unavailable"}
        ),
        None,
    )
    finals = [e for e in hits("final") if e.get("text")]
    data = dict(
        worker=trial["worker"],
        turn=number + 1,
        ms=t["ms"],
        aligned=t["aligned"],
        finals=len(finals),
        selections=len(hits("selection")),
        drafts=len(hits("draft_request")),
        phrases=len(releases),
        spoken_inputs=len(hits("synthesis_input")),
        forced=len(hits("manual_end_requested")),
        continued=len(hits("continuation")),
        held=len(hits("conditional_hold")),
        skipped=len(hits("draft_skipped")),
        discarded=len(hits("endpoint_abandoned")),
        preview_off=preview in {"preview_disconnected", "preview_unavailable"},
        detailed=False,
    )
    if not releases or len(finals) != 1:
        return data
    release = releases[0]
    phrase = release["text"]
    ref = identity(finals[0]["text"])

    def matches(e):
        return identity(e.get("text", "")) == ref

    exact = [
        e
        for e in events
        if e["event"] in {"proposal", "preview", "raw_interim", "selection"} and matches(e)
    ]
    private = [e for e in hits("preview") if matches(e)]
    primary = [e for e in exact if e["event"] != "preview"]
    requests = [e for e in hits("draft_request") if matches(e)]
    tokens = [e for e in hits("draft_token") if matches(e)]
    selected = next(
        (e for e in reversed(hits("selection")) if matches(e) and e["ns"] <= release["ns"]), None
    )
    permission = next(
        (e for e in hits("permission") if matches(e) and (not selected or e["ns"] >= selected["ns"])),
        None,
    )
    commit = next((e for e in reversed(hits("confirmed")) if e["ns"] <= release["ns"]), None)
    if not selected:
        return data

    def one(e):
        return e[0] if len(e) == 1 else None

    def earliest(es):
        return position(es[0]) if es else None

    # A canceled draft can produce the same words. There is no per-render
    # identifier in historical traces, so report only unambiguous matches.
    audio = one([e for e in hits("prepared_pcm") if e["text"] == phrase])
    submit = one([e for e in hits("synthesis_input") if e["text"] == phrase])
    made = one([e for e in hits("opening") if e["text"] == phrase])
    data.update(
        detailed=True,
        hint=selected.get("hint"),
        quiet_at_select=selected["quiet_ms"],
        first_exact=earliest(exact),
        first_local=earliest(private),
        first_primary=earliest(primary),
        matched_writers=len(requests),
        request=position(one(requests)),
        first_token=position(one(tokens)),
        token_wait=baseline(one(tokens), one(requests)),
        head_start=baseline(selected, one(requests)),
        selection=position(selected),
        permission=position(permission),
        permission_wait=baseline(permission, selected),
        opening=position(made),
        submission=position(submit),
        voice_wait=baseline(audio, submit),
        opening_to_audio=baseline(audio, made),
        voice=position(audio),
        commit=position(commit),
        release=position(release),
        framework_delay=baseline(release, commit),
        prepared=release.get("prepared", bool(audio and audio["ns"] <= release["ns"])),
        ready_at_selection=release.get(
            "ready_before_trigger", bool(audio and audio["ns"] <= selected["ns"])
        ),
    )
    if audio and permission:
        # Who was the last prerequisite for a new reply? No estimated gains.
        barrier = max(audio["ns"], permission["ns"])
        observed = baseline(commit, permission)
        data["last_prerequisite"] = (
            "hold"
            if data["held"] and observed is not None and commit["ns"] > barrier + 20_000_000
            else "permission"
            if permission["ns"] >= audio["ns"]
            else "voice"
        )
        data["prepared_before_permission"] = baseline(permission, audio)
        if data["aligned"] and data["ms"] is not None:
            data["return_residual"] = round(data["ms"] - ms(max(release["ns"], audio["ns"]) - origin), 3)
    return data


def collect(path):
    _, logs = load_plan(path)
    for event in logs:
        if event["state"] != "recorded":
            continue
        f = path / (event["label"] + ".json")
        if sha(f) != event["record_sha256"] or sha(f.with_suffix(".flac")) != event["audio_sha256"]:
            raise ValueError("Changed recording")
        trial = json.loads(f.read_text())
        for i in range(len(trial["turns"])):
            yield dict(run=path.name, label=event["label"], **trace(trial, i))


def report(items):
    totals = Counter(r.get("last_prerequisite", "unknown") for r in items)
    aggregate = {
        "n": len(items),
        **{"last_" + k: totals[k] for k in ("permission", "voice", "hold", "unknown")},
    }
    for key in (
        "drafts",
        "first_exact",
        "first_local",
        "first_primary",
        "request",
        "head_start",
        "token_wait",
        "selection",
        "permission",
        "permission_wait",
        "opening",
        "voice_wait",
        "voice",
        "framework_delay",
        "return_residual",
    ):
        xs = [s[key] for s in items if s.get(key) is not None]
        aggregate[key + "_n"] = len(xs)
        aggregate[key + "_median"] = round(statistics.median(xs), 2) if xs else None
    return aggregate


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("dest", type=Path)
    cli.add_argument("runs", nargs="+", type=Path)
    args = cli.parse_args()
    args.dest.mkdir(parents=True, exist_ok=True)
    allrows = []
    summaries = []
    for p in args.runs:
        rows = list(collect(p))
        allrows.extend(rows)
        if rows:
            summaries.append(dict(run=p.name, **report(rows)))
    sheet(args.dest / "path.csv", allrows)
    sheet(args.dest / "path-summary.csv", summaries)
