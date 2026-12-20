"""Full-duplex audio screening with a fixed denominator on the caller clock."""

import argparse
import asyncio
import csv
import hashlib
import io
import json
import math
import os
import random
import statistics
import time
import zipfile
from collections import Counter
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
import soundfile as sf

from bench.device import RATE, read_inputs, score
from bench.duplex_smoke import Quiet, write
from bench.duplex_voice import MODEL, VOICE, voice
from bench.mic_capture import verify_clips
from bench.paired import controller_lock, totals
from bench.scoring import speech_regions
from bench.study_guard import executables
from bench.trial import code_paths, durable, sha
from control.admission import RecordedMeter
from control.rooms import ROOT
from workers.cloud import LEDGER

SEED = 821530
PAPER = Path("results/engineering/duplex")
GRADE = ("opening", "complete", "clear", "note")
CHOICES = ("yes", "no")
FILES = ["duplex_study", "duplex_bridge", "duplex_voice", "duplex_smoke", "mic_capture", "paired", "study_guard"]
SOURCES = [
    ("public", Path("bench/callers/requests")),
    ("dialogue1", Path("runs/inputs/fresh-dialogue/1")),
    ("dialogue2", Path("runs/inputs/fresh-dialogue/2")),
    ("barge1", Path("runs/inputs/challenge-1/barge")),
    ("barge2", Path("runs/inputs/challenge-2/barge")),
]


def file_json(p):
    return json.loads(p.read_text())


def archive(paths):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        for key in sorted(paths):
            if Path(key).suffix in (".py", ".ts", ".js", ".html", ".css", ".md"):
                z.writestr(zipfile.ZipInfo(key), Path(key).read_bytes(), zipfile.ZIP_DEFLATED)
    return stream.getvalue()


def prepare():
    sources = {p.relative_to(ROOT).as_posix(): sha(p) for p in code_paths({"strategy": "duplex"})}
    for file in [
        PAPER / "PROTOCOL.md",
        Path("tests/test_duplex_study.py"),
        *(Path("bench") / (name + ".py") for name in FILES),
    ]:
        sources[str(file)] = sha(file)
    method = archive(sources)
    calls, inputs = [], {}
    for key, directory in SOURCES:
        manifest = directory / "input.json"
        scenario = file_json(manifest)
        turns = scenario["turns"]
        if len(turns) != (24 if key == "public" else 2 if key.startswith("barge") else 10):
            raise ValueError("Panel size")
        inputs[str(manifest)] = sha(manifest)
        refs = {}
        if key.startswith("dialogue"):
            gold = directory / "review-only.json"
            inputs[str(gold)] = sha(gold)
            refs = {r["file"]: r for r in file_json(gold)["clips"]}
            if len(refs) != len(turns):
                raise ValueError("Bad references")
        for t in turns:
            src = directory / t["file"]
            if src.parent != directory or src.suffix != ".flac" or str(src) in inputs:
                raise ValueError("Invalid source name")
            inputs[str(src)] = sha(src)
            if refs and inputs[str(src)] != refs[t["file"]]["sha256"]:
                raise ValueError("Wrong reference")
        if [bool(t.get("interrupt")) for t in turns] != [
            key.startswith("barge") and i == 0 for i in range(len(turns))
        ]:
            raise ValueError("Interruption labels changed")
        order = list(range(len(turns)))
        if key == "public":
            random.Random(SEED).shuffle(order)
        for group in [[i] for i in order] if key == "public" else [order]:
            calls.append(dict(call=len(calls) + 1, source=key, manifest=str(manifest), group=group))
    return dict(
        version=1,
        seed=SEED,
        model=MODEL,
        voice=VOICE,
        eagerness="high",
        method=hashlib.sha256(method).hexdigest(),
        binaries=executables(),
        sources=sources,
        inputs=inputs,
        calls=calls,
    ), method


def validate(root, seal):
    spec, blob = prepare()
    if (
        not seal
        or sha(root / "plan.json") != seal
        or file_json(root / "plan.json") != spec
        or (root / "method.zip").read_bytes() != blob
    ):
        raise ValueError("Changed plan, source or environment")
    return spec


def sample(call):
    scenario, clips = read_inputs(Path(call["manifest"]), RATE)
    return dict(notes=scenario.get("notes", ""), turns=[scenario["turns"][i] for i in call["group"]]), [
        clips[i] for i in call["group"]
    ]


async def record(root, call, scenario, clips):
    from bench.duplex_bridge import run_browser

    t0 = time.monotonic_ns()
    voice_log, returned, packet_log = [], [], []
    receipt = dict(call=call["call"], before=totals(), status="unavailable", start_ns=t0)
    meter = RecordedMeter(LEDGER, Quiet())

    @asynccontextmanager
    async def service(notes, emit, log):
        async def send_to_rtc(pcm):
            packet_log.append((time.monotonic_ns(), len(pcm) // 2))
            returned.append(pcm)
            await emit(pcm)

        async with voice(meter, voice_log, notes, send_to_rtc, log) as send:
            yield send

    data = None
    try:
        data, events, offsets, network = await run_browser(service, scenario, clips, call_limit=110)
        receipt.update(status="recorded", events=events, offsets=offsets, network=network)
    except (Exception, asyncio.CancelledError) as exc:
        partial = getattr(exc, "incomplete_browser_call", None) or {}
        data = partial.get("samples")
        receipt.update(
            status="failed",
            error=type(exc).__name__,
            events=partial.get("events", []),
            offsets=partial.get("offsets", []),
            network=dict(partial.get("recorder", {}), bridge=partial.get("bridge", {})),
        )
        if isinstance(exc, asyncio.CancelledError):
            raise
    finally:
        receipt.update(
            ledger=meter.ledger(), voice=voice_log, packets=packet_log, stop_ns=time.monotonic_ns()
        )
        meter.close()
        receipt["after"] = totals()
        for name, signal, rate in (
            ("stereo", data, RATE),
            ("forward", np.frombuffer(b"".join(returned), "<i2"), 24000),
        ):
            if signal is not None and len(signal):
                dest = root / (name + ".flac")
                sf.write(dest, signal, rate, subtype="PCM_16")
                receipt[name] = sha(dest)
        write(root / "record.json", receipt)
    return receipt


def reconcile(r):
    if set(r["ledger"]) - {"openai"}:
        return False
    expected = sum(r["ledger"].get("openai", {}).get(k, 0) for k in ("posted", "unresolved"))
    return all(
        r["after"].get(p, 0) - r["before"].get(p, 0) == (expected if p == "openai" else 0)
        for p in ("openai", "deepgram", "elevenlabs")
    )


async def collect(root, spec):
    if not os.environ.get("OPENAI_API_KEY"):
        raise ValueError("Missing authorized credential")
    with controller_lock(LEDGER.parent), (root / "attempts.jsonl").open("x") as f:
        for c in spec["calls"]:
            p = root / str(c["call"])
            p.mkdir()
            durable(f, dict(call=c["call"], state="started"))
            if any(sha(Path(k)) != v for k, v in {**spec["sources"], **spec["inputs"]}.items()):
                raise ValueError("Changed sources")
            receipt = await record(p, c, *sample(c))
            durable(f, dict(call=c["call"], state="finished", sha=sha(p / "record.json")))
            usage = receipt["ledger"].get("openai", {})
            print(
                c["call"],
                c["source"],
                receipt["status"],
                usage.get("posted"),
                usage.get("unresolved"),
                flush=True,
            )
            if not reconcile(receipt) or usage.get("unresolved") or not usage.get("posted"):
                raise RuntimeError("Unverified usage, retaining remaining offers")
    print("evidence", sha(root / "attempts.jsonl"))


def verify(root, spec, digest):
    log = root / "attempts.jsonl"
    if not digest or sha(log) != digest:
        raise ValueError("Wrong observation hash")
    records = {}
    data = [json.loads(x) for x in log.read_text().splitlines()]
    if len(data) > len(spec["calls"]) * 2:
        raise ValueError("Extra calls")
    for i, line in enumerate(data):
        n = spec["calls"][i // 2]["call"]
        if i % 2 == 0:
            if line != {"call": n, "state": "started"}:
                raise ValueError("Wrong call order")
            continue
        p = root / str(n)
        if line != {"call": n, "state": "finished", "sha": sha(p / "record.json")}:
            raise ValueError("Changed record")
        r = file_json(p / "record.json")
        if r["call"] != n:
            raise ValueError("Mismatched recording")
        for key in ("stereo", "forward"):
            if key in r and r[key] != sha(p / (key + ".flac")):
                raise ValueError("Corrupted audio")
        records[n] = r
    return records


def call_faults(r):
    issues = []
    if r.get("status") != "recorded":
        return ["missing" if not r else "transport_failure"]
    if not reconcile(r) or r["ledger"].get("openai", {}).get("unresolved") != 0:
        issues.append("ledger")
    if r["network"]["gaps"]:
        issues.append("recorder_gap")
    stats = r["network"]["bridge"]
    for k in (
        "input_errors",
        "input_overflows",
        "output_overflows",
        "early_return_samples",
        "signal_after_stop",
        "unsubmitted_samples",
        "unsent_packets",
        "packet_delta",
    ):
        if stats[k]:
            issues.append(k)
    if any(e["event"] == "rejected_packet" and not e["hello"] for e in r["events"]):
        issues.append("unidentified_input")
    if any(e["event"] in {"provider_error", "early_return", "bridge_failure"} for e in r["events"]):
        issues.append("bridge_fault")
    count = Counter(e["kind"] for e in r["voice"])
    issues.extend(k for k in ("failure", "tail_audio", "compatibility_fault") if count[k])
    if any(count[k] != 1 for k in ("ready", "settlement", "stopped", "reserve")):
        issues.append("unverified_voice")
    for e in r["voice"]:
        if e["kind"] == "stopped" and (
            not e["settled"]
            or e["waiting"]
            or e["packets"] != stats["sent_packets"]
            or e["emitted"] != stats["submitted_samples"] * 2
        ):
            issues.append("unfinished_stream")
    if "forward" not in r or "stereo" not in r:
        issues.append("no_audio")
    return issues


def timing(turn, valid):
    if turn.get("first") is None:
        return dict(ms=None, early=False, timed=False, center=False, strict=False)
    delta = turn["first"] - turn["end"]
    margin = RATE // 50
    timed = bool(valid and delta >= 0)
    return dict(
        ms=1000 * delta / RATE,
        early=bool(delta < 0),
        timed=timed,
        center=timed and delta < RATE // 2,
        strict=timed and margin <= delta < RATE // 2 - margin,
    )


def input_correlation(data, start, template):
    actual = data[start : start + len(template), 0].astype(np.float64)
    if len(actual) != len(template) or np.std(actual) == 0 or np.std(template) == 0:
        return 0.0
    return float(np.corrcoef(actual, template)[0, 1])


def raw_player(root, n, r):
    path = root / str(n) / "stereo.flac"
    if sf.info(path).subtype != "PCM_16":
        raise ValueError("Expected PCM16 capture")
    x, sr = sf.read(path, dtype="int16")
    if (
        sr != RATE
        or x.ndim != 2
        or x.shape[1] != 2
        or len(x) != r["network"]["bridge"]["recorder_frames"]
    ):
        raise ValueError("Bad stereo")
    return x


def playout(root, n, r):
    """First *service* sound reaching the bridge, separate from the caller statistic."""
    frames, rate = sf.read(root / str(n) / "forward.flac", dtype="int16")
    if rate != 24000 or frames.ndim != 1 or len(frames) != sum(k for _, k in r["packets"]):
        raise ValueError("Bad service output")
    events = speech_regions(frames, rate)
    if not events:
        return None
    target = events[0][0]
    (start,) = [e["ns"] for e in r["events"] if e["event"] == "pcm_uplink"]
    for ns, duration in r["packets"]:
        if target < duration:
            return round((ns - start) / 1e6, 3)
        target -= duration
    raise ValueError("Bad packet bounds")


def opening(r, x, scenario, clips, faults):
    turns = scenario["turns"]
    score(x, RATE, turns, clips, r["offsets"], r["network"]["gaps"])
    regions = speech_regions(x[:, 1], RATE)
    if regions and regions[0][0] < turns[0]["start"]:
        faults.append("before_first_prompt")
    bounds = [t["start"] for t in turns] + [len(x)]
    if any(a < 0 or b <= a for a, b in zip(bounds, bounds[1:], strict=False)):
        raise ValueError("Wrong turn order")
    evidence, outside = verify_clips(x[:, 0], clips, bounds[:-1])
    for i, (t, clip) in enumerate(zip(turns, clips, strict=True)):
        t.update(evidence[i], mic_outside=outside)
        t["drift_samples"] = t["end"] - t["start"] - round(t["end_ms"] * RATE / 1000)
        if outside or t["mic_changed"] or t["drift_samples"]:
            faults.append("mic_integrity")
        after_interrupt = bool(i and turns[i - 1].get("interrupt"))
        t["whole"] = input_correlation(x, t["start"], clip)
        t["boundary"] = bounds[i + 1]
        t["previous_overlap"] = max(
            (b - t["start"] for a, b in regions if a < t["start"] < b), default=0
        )
        if t["previous_overlap"] and not after_interrupt:
            faults.append("previous_overlap")
        if not t["aligned"] or t["whole"] < 0.98:
            faults.append("correlation")
        t["residual_ms"] = 1000 * t["previous_overlap"] / RATE if after_interrupt else None
        t["caller_start_ms"] = t["start"] * 1000 / RATE
        t["head_drift_ms"] = round(1000 * (t["end"] - t["start"]) / RATE - t["end_ms"], 3)
    return turns


def describe(c, r, root):
    n = c["call"]
    scenario, clips = sample(c)
    faults = call_faults(r)
    t = scenario["turns"]
    x = first = None
    if r.get("status") == "recorded" and "stereo" in r:
        x = raw_player(root, n, r)
        try:
            t = opening(r, x, scenario, clips, faults)
            if "forward" in r:
                first = playout(root, n, r)
        except (ArithmeticError, IndexError, KeyError, TypeError, ValueError):
            faults.append("invalid_measurement")
            x = None
            t = sample(c)[0]["turns"]
    estim = r.get("ledger", {}).get("openai", {})
    stats = r.get("network", {}).get("bridge", {})
    settled = next((event for event in r.get("voice", []) if event["kind"] == "settlement"), {})
    details = dict(
        call=n,
        source=c["source"],
        state=r.get("status", "missing"),
        faults=" ".join(sorted(set(faults))),
        seconds=settled.get("seconds"),
        voice_micros=settled.get("micros"),
        posted=estim.get("posted"),
        unresolved=estim.get("unresolved"),
        delegations=sum(e["kind"] == "delegation" for e in r.get("voice", [])),
        answered=sum(e["kind"] == "answered_delegation" for e in r.get("voice", [])),
        gaps=len(r.get("network", {}).get("gaps", [])),
        pcm_sha=r.get("stereo"),
        forward_sha=r.get("forward"),
        **{
            k: stats.get(k)
            for k in (
                "sent_packets",
                "peak_input_gap_ms",
                "peak_input_queue_ms",
                "peak_capture_ms",
                "peak_source_queue_ms",
                "early_return_samples",
                "silence_after_stop",
                "signal_after_stop",
                "packet_delta",
            )
        },
    )
    rows = []
    samples = {}
    for i, turn in enumerate(t):
        code = (n, i + 1)
        baseline = turn.get("end", 0) * 1000 / RATE
        part = c["source"]
        group = (
            "setup"
            if turn.get("interrupt")
            else "repair"
            if part.startswith("barge")
            else ("dialogue" if part.startswith("dialogue") else turn["kind"])
        )
        rows.append(
            dict(
                call=n,
                turn=i + 1,
                group=group,
                source=part,
                index=c["group"][i] + 1,
                faults=details["faults"],
                aligned=turn.get("aligned", False),
                whole=turn.get("whole"),
                mic_changed=turn.get("mic_changed"),
                mic_max_error=turn.get("mic_max_error"),
                mic_outside=turn.get("mic_outside"),
                drift_samples=turn.get("drift_samples"),
                head_drift_ms=turn.get("head_drift_ms"),
                start=turn.get("start"),
                end=turn.get("end"),
                first=turn.get("first"),
                stop=turn.get("boundary"),
                residual_ms=turn.get("residual_ms"),
                service_packet_ms=round(first - baseline, 3) if first is not None and i == 0 else None,
                **timing(turn, not faults),
            )
        )
        if x is not None and group != "setup":
            left = 0 if i == 0 or group == "repair" else turn["start"]
            samples[code] = x[left : turn["boundary"]].copy()
    return details, rows, samples


def encode(x):
    f = io.BytesIO()
    sf.write(f, x, RATE, format="FLAC", subtype="PCM_16")
    return f.getvalue()


def sheet(path, items):
    if not items:
        raise ValueError("Empty table")
    with path.open("x", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(items[0]))
        writer.writeheader()
        writer.writerows(items)


def evidence(root, spec, records):
    details, rows = [], []
    items = {}
    packets = [[], [], []]
    assigned = 0
    rng = random.Random(SEED + 1)
    for c in spec["calls"]:
        n = c["call"]
        whole, entries, samples = describe(c, records.get(n, {}), root)
        details.append(whole)
        rows.extend(entries)
        src = Path(c["manifest"])
        base = file_json(src)
        for row in entries:
            if row["group"] == "setup":
                continue
            i = row["turn"]
            t = base["turns"][row["index"] - 1]
            ref = ""
            if row["group"] == "dialogue":
                ref = file_json(src.with_name("review-only.json"))["clips"][i - 1]
                if ref["file"] != t["file"]:
                    raise ValueError("Mismatched grade reference")
                ref = ref["reference"]
            elif row["group"] == "repair":
                ref = "Stop the earlier explanation and answer the latest question. Listen to both speakers."
            data = encode(samples[(n, i)]) if (n, i) in samples else None
            reviews = (
                2
                if n <= 8
                or row["group"] == "repair"
                or (row["group"] == "dialogue" and (i - 1) % 3 == 0)
                else 1
            )
            assigned += 1
            if data is None:
                continue
            for j in range(reviews):
                code = f"{rng.getrandbits(72):018x}"
                idx = (assigned + j) % 3
                item = dict(
                    id=code,
                    notes=base.get("notes", ""),
                    prior=json.dumps(
                        [turn["text"] for turn in base["turns"][: i - 1]], ensure_ascii=False
                    ),
                    question=t["text"],
                    criterion=ref,
                    hash=hashlib.sha256(data).hexdigest(),
                    **dict.fromkeys(GRADE, ""),
                )
                packets[idx].append(item)
                if code in items:
                    raise ValueError("Nonunique listening ID")
                items[code] = ((n, i), data)
    for table in packets:
        rng.shuffle(table)
    return details, rows, packets, items


def blind(root, packets, items):
    for n, table in enumerate(packets, 1):
        p = root / "review" / str(n)
        p.mkdir(parents=True)
        if table:
            sheet(p / "review.csv", table)
            for row in table:
                (p / (row["id"] + ".flac")).write_bytes(items[row["id"]][1])
        print("listener", n, len(table))


def apply_grades(root, packets, items):
    votes = {}
    for n, table in enumerate(packets, 1):
        if not table:
            continue
        p = root / "review" / str(n)
        for name in ("review", "graded"):
            with (p / (name + ".csv")).open(newline="") as f:
                reader = csv.DictReader(f)
                if reader.fieldnames != list(table[0]):
                    raise ValueError("Changed columns")
                for ref, actual in zip(table, reader, strict=True):
                    if name == "review":
                        if ref != actual:
                            raise ValueError("Changed review")
                        continue
                    if any(actual[k] != v for k, v in ref.items() if k not in GRADE):
                        raise ValueError("Changed review material")
                    if any(actual[k] not in CHOICES for k in GRADE[:3]) or not actual["note"].strip():
                        raise ValueError("Incomplete grade")
                    code = ref["id"]
                    if sha(p / (code + ".flac")) != ref["hash"]:
                        raise ValueError("Changed listening audio")
                    votes.setdefault(items[code][0], []).append({k: actual[k] for k in GRADE})
    return votes


def decision(row, grades):
    ratings = {k: bool(grades) and all(g[k] == "yes" for g in grades) for k in GRADE[:3]}
    good = all(ratings.values()) and row["group"] != "setup"
    return dict(
        reviewers=len(grades),
        disagree=any(len({g[k] for g in grades}) > 1 for k in GRADE[:3]),
        **ratings,
        heard_good=good,
        useful=good and row["timed"],
        success=good and row["strict"],
        central_success=good and row["center"],
        note=" | ".join(g["note"] for g in grades),
    )


def summary(rows):
    values = []
    for group in (
        "public",
        "request",
        "question",
        "dialogue",
        "dialogue1",
        "dialogue2",
        "repair",
        "all",
    ):
        subset = [
            r
            for r in rows
            if r["group"] != "setup" and (group == "all" or group in {r["group"], r["source"]})
        ]
        ms = sorted(r["ms"] for r in subset if r["timed"])
        values.append(
            dict(
                group=group,
                offered=len(subset),
                invalid=sum(bool(r["faults"]) for r in subset),
                missing_or_silent=sum(r["ms"] is None for r in subset),
                **{
                    k: sum(bool(r[k]) for r in subset)
                    for k in (
                        "early",
                        "timed",
                        "reviewers",
                        "disagree",
                        "opening",
                        "complete",
                        "clear",
                        "heard_good",
                        "useful",
                        "strict",
                        "success",
                        "central_success",
                    )
                },
                p50=round(statistics.median(ms), 3) if ms else None,
                p95=round(ms[math.ceil(0.95 * len(ms)) - 1], 3) if ms else None,
            )
        )
    return values


def report(root, spec, receipt, details, rows, votes, out):
    graded = [dict(**r, **decision(r, votes.get((r["call"], r["turn"]), []))) for r in rows]
    if len(graded) != 48 or len(details) != 28 or sum(r["group"] == "setup" for r in graded) != 2:
        raise ValueError("Missing scheduled offers")
    out.mkdir(parents=True, exist_ok=False)
    sheet(out / "sessions.csv", details)
    sheet(out / "turns.csv", graded)
    sheet(out / "summary.csv", summary(graded))
    (out / "method.zip").write_bytes((root / "method.zip").read_bytes())
    (out / "plan.json").write_bytes((root / "plan.json").read_bytes())
    write(
        out / "receipt.json",
        dict(
            plan=sha(root / "plan.json"),
            attempts=receipt,
            grades={str(p.parent.name): sha(p) for p in sorted((root / "review").glob("*/graded.csv"))},
            output={p.name: sha(p) for p in sorted(out.glob("*"))},
        ),
    )
    print(
        "posted",
        sum(r["posted"] or 0 for r in details),
        "unresolved",
        sum(r["unresolved"] or 0 for r in details),
    )


def main():
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("prepare", "collect", "listen", "report"))
    cli.add_argument("root", type=Path)
    cli.add_argument("--paid", action="store_true")
    cli.add_argument("--seal")
    cli.add_argument("--evidence")
    cli.add_argument("--out", type=Path)
    a = cli.parse_args()
    if (a.action == "collect") != a.paid:
        cli.error("Only collect requires --paid")
    root = a.root
    if a.action == "prepare":
        spec, method = prepare()
        root.mkdir(parents=True, exist_ok=False)
        write(root / "plan.json", spec)
        (root / "method.zip").write_bytes(method)
        print(sha(root / "plan.json"), len(spec["calls"]))
        return
    plan = validate(root, a.seal)
    if a.action == "collect":
        asyncio.run(collect(root, plan))
        return
    source = verify(root, plan, a.evidence)
    details, rows, packets, items = evidence(root, plan, source)
    if a.action == "listen":
        blind(root, packets, items)
    elif not a.out:
        cli.error("Missing destination")
    else:
        report(root, plan, a.evidence, details, rows, apply_grades(root, packets, items), a.out)


if __name__ == "__main__":
    main()
