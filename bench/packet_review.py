"""Audit a complete neutral run of provider_packets without contacting a provider."""

import argparse
import hashlib
import json
import math
from pathlib import Path

import soundfile as sf

from bench.development import sheet
from bench.provider_packets import PROFILES, schedule, sha, sources, write
from workers.response_text import ResponseText
from workers.voice_streams import ProviderFault


def require(condition, message):
    if not condition:
        raise ValueError(message)


def replay(events, model):
    proof = ResponseText(model)
    result = ""
    for event in events:
        proof.observe(event)
        if event["type"] == "response.output_text.delta":
            result += event["delta"]
    require(proof.completed and result.strip(), "Missing reply")
    return result


def read_text(row, record):
    events = record["events"]
    model, tier = PROFILES[row["profile"]]
    require(replay(events, model) == record["output"], "Different reassembly")
    final = events[-1]["response"]
    require(final["model"] == model and final["status"] == "completed", "Unexpected model or status")
    deltas = [e for e in events if e["type"] == "response.output_text.delta" and e["delta"]]
    # Replace one nonempty fragment with a different value in a copy, leaving
    # the supplied part and terminal confirmations unchanged. Try each in turn.
    rejected = 0
    for target in deltas:
        altered = [dict(e, delta=e["delta"] + "x") if e is target else e for e in events]
        try:
            replay(altered, model)
        except ProviderFault:
            rejected += 1
    return dict(
        profile=row["profile"],
        model=model,
        requested_tier=tier,
        reported_tier=final.get("service_tier"),
        events=len(events),
        deltas=len(deltas),
        mutations_rejected=rejected,
        all_rejected=rejected == len(deltas),
        text_done=sum(e["type"] == "response.output_text.done" for e in events),
        content_done=sum(
            e["type"] == "response.content_part.done" and e["part"]["type"] == "output_text"
            for e in events
        ),
        message_done=sum(
            e["type"] == "response.output_item.done" and e["item"]["type"] == "message" for e in events
        ),
        final_output="output" in final,
        indexed=all("output_index" in d and "content_index" in d for d in deltas),
        first_delta_ms=deltas[0]["at"],
        terminal_ms=events[-1]["at"],
        text_sha256=hashlib.sha256(record["output"].encode()).hexdigest(),
    )


def characters(alignment):
    """No imputation of absent evidence. Keep each chunk's clock separate."""
    if not isinstance(alignment, dict):
        return None
    letters = alignment.get("chars", alignment.get("characters"))
    if (
        not isinstance(letters, list)
        or not letters
        or not all(isinstance(x, str) and x for x in letters)
    ):
        return None
    values = "".join(letters)
    starts = alignment.get("charStartTimesMs", alignment.get("char_start_times_ms"))
    durations = alignment.get("charDurationsMs", alignment.get("char_durations_ms"))
    seconds = starts is None and durations is None
    if seconds:
        starts = alignment.get("character_start_times_seconds")
        durations = alignment.get("character_end_times_seconds")
    if not all(
        isinstance(seq, list)
        and len(seq) == len(letters)
        and all(type(x) in (int, float) and math.isfinite(x) and x >= 0 for x in seq)
        for seq in (starts, durations)
    ) or starts != sorted(starts):
        return values, None
    if seconds:
        if any(a > b for a, b in zip(starts, durations, strict=True)):
            return values, None
        return values, 1000 * max(durations)
    return values, max(a + b for a, b in zip(starts, durations, strict=True))


def alignment_info(packets, field, text):
    observed = []
    for p in packets:
        value = p.get(field)
        if field == "normalizedAlignment" and value is None:
            value = p.get("normalized_alignment")
        observed.append(characters(value))
    result = [x for x in observed if x is not None]
    assembled = "".join(t for t, _ in result)
    times = [end for _, end in result if end is not None]
    return dict(
        present=len(result),
        count=len(assembled),
        matched=assembled.strip() == text.strip() if result else None,
        timed=len(times),
        max_end_ms=round(max(times), 3) if times else None,
        within_packet=sum(
            obs is not None and obs[1] is not None and obs[1] <= p["samples"] / 24
            for p, obs in zip(packets, observed, strict=True)
        ),
    )


def read_voice(root, row, record):
    n, events = record["n"], record["events"]
    path = root / f"{n}.flac"
    require(
        record["recording"] == path.name and not path.is_symlink() and sha(path) == record["sha256"],
        "Different recording",
    )
    with sf.SoundFile(path) as stream:
        require(
            stream.samplerate == 24000
            and stream.channels == 1
            and stream.subtype == "PCM_16"
            and stream.format == "FLAC",
            "Unexpected format",
        )
        pcm = stream.read(dtype="int16").astype("<i2").tobytes()
    offset = 0
    for i, packet in enumerate(events):
        flags = [packet[k] for k in ("isFinal", "is_final") if k in packet]
        require(
            all(v is None or type(v) is bool for v in flags)
            and (not flags or all(flags) == any(flags))
            and any(flags) == (i == len(events) - 1),
            "Incorrect terminal",
        )
        count = packet["samples"]
        require(type(count) is int and count >= 0, "Incorrect packet size")
        stop = offset + 2 * count
        require(
            stop <= len(pcm) and hashlib.sha256(pcm[offset:stop]).hexdigest() == packet["pcm_sha256"],
            "Changed audio packet",
        )
        offset = stop
    require(offset == len(pcm) == 2 * record["samples"] and offset > 0, "Unmatched samples")
    active = [p for p in events if p["samples"]]
    details = {}
    for tag, field in (("source", "alignment"), ("normalized", "normalizedAlignment")):
        details.update({tag + "_" + k: v for k, v in alignment_info(active, field, row["text"]).items()})
    return dict(
        mode=row["action"],
        events=len(events),
        packets=len(active),
        samples=record["samples"],
        duration_ms=round(record["samples"] / 24, 3),
        first_pcm_ms=active[0]["at"],
        last_pcm_ms=active[-1]["at"],
        terminal_ms=events[-1]["at"],
        recording_sha256=record["sha256"],
        **details,
    )


def verify_cost(plan, cost):
    before, ledger, after = plan["before"], cost["ledger"], cost["after"]
    require(
        set(ledger) == {"elevenlabs", "openai"}
        and ledger["elevenlabs"]["reserved"] == plan["units"] * 180,
        "Unexpected reservation",
    )
    amounts = {}
    for name in sorted(set(before) | set(ledger) | set(after)):
        item = ledger.get(name, dict(reserved=0, posted=0, unresolved=0))
        held = item["posted"] + item["unresolved"]
        require(
            all(type(v) is int and v >= 0 for v in item.values())
            and held <= item["reserved"]
            and held == after.get(name, 0) - before.get(name, 0),
            "Unreconciled ledger window",
        )
        amounts[name] = dict(**item, estimated_micros=held)
    return amounts


def report(root, destination):
    plan = json.loads((root / "plan.json").read_text())
    cost = json.loads((root / "cost.json").read_text())
    records = list(map(json.loads, (root / "events.jsonl").read_text().splitlines()))
    jobs = schedule()
    require(plan["source"] == sources(), "Replay source changed")
    require(plan["schedule"] == jobs and len(records) == 2 * len(jobs), "Incomplete or changed schedule")
    require(
        plan["units"] == sum(len(j["text"]) + 2 for j in jobs if j["action"] != "response"),
        "Different size",
    )
    amounts = verify_cost(plan, cost)
    text, audio = [], []
    for i, row in enumerate(jobs):
        began, record = records[2 * i : 2 * i + 2]
        require(
            began == dict(n=i, state="start") and record["n"] == i and record["state"] == "received",
            "Missing, failed or repeated submission",
        )
        times = [e["at"] for e in record["events"]]
        require(
            times and times == sorted(times) and all(math.isfinite(t) and t >= 0 for t in times),
            "Bad clock",
        )
        if row["action"] == "response":
            text.append(dict(n=i, **read_text(row, record)))
        else:
            audio.append(dict(n=i, **read_voice(root, row, record)))
    files = {k: sha(root / k) for k in ("cost.json", "events.jsonl", "plan.json")}
    destination.mkdir(parents=True, exist_ok=False)
    sheet(destination / "text.csv", text)
    sheet(destination / "speech.csv", audio)
    write(
        destination / "summary.json",
        dict(
            costs=amounts,
            sources=plan["source"],
            files=files,
            responses=len(text),
            syntheses=len(audio),
            fragments=sum(t["deltas"] for t in text),
            rejected=sum(t["mutations_rejected"] for t in text),
            report_sha256=sha(Path(__file__)),
        ),
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("destination", type=Path)
    report(**vars(cli.parse_args()))
