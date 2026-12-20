"""Eligibility-neutral local waits on ten archived development calls.

Read only synthetic call JSON. Never open a recording, ledger, or key. Run
from the project directory. No decisions in this file are visible to workers.
"""

import csv
import hashlib
import json
import math
import statistics
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOTS = ["repair-en-04"] + [
    f"phonon-{i}-1/phonon-{i}-1-{arm}" for i in (1, 2) for arm in ("combined", "phonon")
]
MS = 1_000_000


def key(text):
    # Exact identity used by the worker, including all internal punctuation.
    return " ".join(text.split()).replace("’", "'").rstrip("?!.")


def single(items):
    return items[0] if len(items) == 1 else None


def spans(stream):
    """Only adjacent, matched worker events can delimit a reservation."""

    for i, start in enumerate(stream):
        if start["event"] != "permit_begin":
            continue
        provider = start["provider"]
        if provider == "deepgram":
            continue
        event = {"openai": "generation_sent", "elevenlabs": "synthesis_input"}[provider]
        if len(stream) <= i + 2:
            raise ValueError("Incomplete submission")
        sent, done = stream[i + 1 : i + 3]
        if not (
            sent["event"] == event
            and done["event"] == "provider_sent"
            and done["provider"] == provider
            and done["permit"] == start["permit"]
            and start["ns"] <= sent["ns"] <= done["ns"]
        ):
            raise ValueError("Ambiguous submission")
        before = stream[i - 1] if i > 0 else None
        draft = (
            before
            if before
            and provider == "openai"
            and before["event"] == "draft_request"
            and not sent["intent"]
            else None
        )
        yield dict(
            provider=provider,
            draft=draft,
            start=start,
            sent=sent,
            done=done,
            pre=sent["ns"] - start["ns"],
            post=done["ns"] - sent["ns"],
        )


def interval_row(stream, t, rate, charges, peak):
    def get(kind, text=None):
        return [
            e
            for e in stream
            if e["event"] == kind and (text is None or e.get("text") == text)
        ]

    if not t["aligned"] or rate != 48000:
        raise ValueError("Unexpected alignment")
    if len(get("voiced_pcm")) != 1:
        raise ValueError("Uncertain onset")
    gap = t["first"] - t["end"]
    if abs(gap * 1000 / rate - t["ms"]) > 0.00051:
        raise ValueError("Recorded delay mismatch")
    limit = get("voiced_pcm")[0]["ns"]
    launch = [c for c in charges if t["ns"] <= c["start"]["ns"] <= c["sent"]["ns"] <= limit]
    gross = sum(c["pre"] for c in launch)
    release = get("release")[0]
    final = single(get("final"))
    q = key(final["text"]) if final else None
    prompt = single([e for e in get("draft_request") if key(e["text"]) == q])
    writer = single([c for c in launch if prompt and c["draft"] is prompt])
    voice = single([c for c in launch if c["provider"] == "elevenlabs"
                    and c["sent"]["text"] == release["text"]])
    audio = single(get("prepared_pcm", release["text"]))
    sub = single(get("synthesis_input", release["text"]))
    permit = single([e for e in get("permission") if key(e["text"]) == q])
    token = single([e for e in get("draft_token") if key(e["text"]) == q])
    token_wait = None
    if writer and token and token["ns"] >= writer["done"]["ns"]:
        token_wait = token["ns"] - writer["done"]["ns"]
    waited = audio["ns"] - sub["ns"] if audio and sub else None
    leg = None
    if writer and audio and sub and permit and audio["ns"] >= sub["ns"]:
        # Remove the entire writer/Flash interval and assume no reordering or
        # opposition from any other stage, except the unchanged permission.
        taxed = writer["pre"] + (voice["pre"] if voice else 0)
        leg = min(taxed, max(0, audio["ns"] - permit["ns"]))
    late = gap * 2 >= rate
    excess = (gap - rate // 2) * 1_000_000_000
    # Compare exactly using integer sample distance and integer nanoseconds.
    gross_could = late and gross * rate > excess
    leg_could = late and leg is not None and leg * rate > excess
    overlap = max(0, min(peak[1], limit) - max(peak[0], t["ns"]))
    return {
        "gap_samples": gap,
        "late_raw": late,
        "peak_window_ms": overlap / MS,
        "reservations": len(launch),
        "gross_ms": gross / MS,
        "gross_could": gross_could,
        "matching_text_ms": writer["pre"] / MS if writer else None,
        "matching_speech_ms": voice["pre"] / MS if voice else None,
        "writer_wait_ms": token_wait / MS if token_wait is not None else None,
        "speech_wait_ms": waited / MS if waited is not None else None,
        "permission_limited_ms": leg / MS if leg is not None else None,
        "leg_could": leg_could,
    }


def rows(root, worker):
    p = Path("runs", root, worker + ".json")
    raw = p.read_bytes()
    rec = json.loads(raw)
    events = rec["events"]
    if any(e.get("clock_id") != "worker" for e in events):
        raise ValueError("Wrong clock")
    if any(a["ns"] > b["ns"] for a, b in zip(events, events[1:])):
        raise ValueError("Clock moved backward")
    payments = list(spans(events))
    if len(payments) != sum(e["event"] == "provider_sent" for e in events):
        raise ValueError("Lost submission")
    stats = single([e["media"] for e in events if e["event"] == "input_stats"])
    peak = stats["loop_lag"]
    at = peak["peak_at_ns"]
    interval = at - round(peak["peak_ms"] * MS), at
    preview = single([e for e in events if e["event"] == "preview_connected"])
    first = single([e for e in events if e["event"] == "input_audio"])
    before = next(e for e in reversed(events) if e["ns"] <= interval[0])
    after = next(e for e in events if e["ns"] >= interval[1])
    if len(rec["turns"]) != 10:
        raise ValueError("Unexpected count")
    header = dict(run=root, worker=worker)
    call = dict(
        **header,
        source_sha256=hashlib.sha256(raw).hexdigest(),
        loop_peak_ms=peak["peak_ms"],
        before=before["event"],
        after=after["event"],
        turn_before=before.get("turn_id"),
        media_capture_peak_ms=stats["capture_wait"]["peak_ms"],
        controller_peak_ms=rec["network"]["controller"]["peak_delay_ms"],
        preview_start_ms=preview["elapsed_ms"],
        preview_before_audio_ms=(first["ns"] - preview["ns"]) / MS,
        preview_drop_count=sum(e["event"] == "preview_dropped" for e in events),
        peak_precharged_ms=round(sum(
            max(0, min(at, c["sent"]["ns"]) - max(interval[0], c["start"]["ns"]))
            for c in payments
        ) / MS, 6),
    )
    intervals = []
    for i, t in enumerate(rec["turns"]):
        end = rec["turns"][i + 1]["ns"] if i + 1 < len(rec["turns"]) else math.inf
        stream = [e for e in events if t["ns"] <= e["ns"] < end]
        item = interval_row(stream, t, rec["rate"], payments, interval)
        intervals.append(dict(**header, turn=i + 1, **item))
    submissions = [
        dict(
            **header,
            provider=c["provider"],
            pre_ms=c["pre"] / MS,
            write_ms=c["post"] / MS,
            admission_ms=(c["start"]["ns"] - c["draft"]["ns"]) / MS if c["draft"] else None,
        )
        for c in payments
    ]
    return call, intervals, submissions


def quantiles(seq):
    if not seq:
        return None
    return [len(seq), round(statistics.median(seq), 3),
            round(sorted(seq)[math.ceil(len(seq) * 0.95) - 1], 3), round(max(seq), 3)]


def save(name, table):
    with (BASE / name).open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(table[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(table)


def main():
    calls, turns, spans_by_call = [], [], []
    for root in ROOTS:
        for fw in ("livekit", "pipecat"):
            call, items, charges = rows(root, fw)
            calls.append(call)
            turns.extend(items)
            spans_by_call.extend(charges)
    save("calls.csv", calls)
    save("turns.csv", turns)
    save("spans.csv", spans_by_call)
    for suffix in ("04", "combined", "phonon"):
        late = [r for r in turns if r["run"].endswith(suffix) and r["late_raw"]]
        print("arm", suffix, len(late), "late",
              sum(r["permission_limited_ms"] == 0 for r in late), "blocked by permission")
        for field in ("writer_wait_ms", "speech_wait_ms", "permission_limited_ms"):
            print(field, quantiles([r[field] for r in late if r[field] is not None]))
    for group in ("repair", "phonon"):
        selected = [r for r in turns if r["run"].startswith(group)]
        late = [r for r in selected if r["late_raw"]]
        print(group, len(selected), "late", len(late), "gross", sum(r["gross_could"] for r in late),
              "eligible", sum(r["permission_limited_ms"] is not None for r in late),
              "leg", sum(r["leg_could"] for r in late))
        for field in ("writer_wait_ms", "speech_wait_ms", "gross_ms", "permission_limited_ms"):
            print(field, quantiles([r[field] for r in late if r[field] is not None]))
        for provider in ("openai", "elevenlabs"):
            relevant = [r for r in spans_by_call
                        if r["run"].startswith(group) and r["provider"] == provider]
            for field in ("admission_ms", "pre_ms", "write_ms"):
                print(provider, field, quantiles([r[field] for r in relevant if r[field] is not None]))


if __name__ == "__main__":
    main()
