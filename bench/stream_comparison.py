"""Pace identical unmarked development audio into isolated private decoders.

Only the decoder selection goes to a child. No credentials, network calls,
recognition hints, training, speech permission or timing gates are involved.
"""

import argparse
import asyncio
import hashlib
import json
import math
import os
import statistics
import sys
import time
import zipfile
from pathlib import Path

from bench.decoder_screen import spelling, variant
from bench.development import sheet
from bench.device import read_inputs
from bench.preview_pace import Collector, assess, trial
from bench.preview_padding import LOGS, PUBLIC, regional
from bench.preview_refresh import child_env
from bench.preview_threads import cpu
from bench.stream_preview import DECODERS, offline
from bench.trial import durable, sha
from scripts.alternate_asr import VERSIONS
from scripts.streaming_models import MODELS, RUNTIME, check
from workers.assisted import Assisted
from workers.turn_policy import identity

SOURCES = {
    "public": PUBLIC,
    "voice1": Path("runs/inputs/challenge-1/clean/input.json"),
    "voice2": Path("runs/inputs/challenge-2/clean/input.json"),
    "names": Path("runs/inputs/name-pairs-01/input.json"),
    "numbers": Path("runs/inputs/quantities-01/input.json"),
}
ARMS = tuple(DECODERS)
BASE = ARMS[0]
CODECS = ("PCM", "PCMU")
FILES = (
    *(
        Path("bench", name + ".py")
        for name in "stream_comparison stream_preview decoder_screen development device preview_pace preview_padding "
        "preview_refresh preview_threads transcription trial".split()
    ),
    *(
        Path("workers", name + ".py")
        for name in "assisted check_speech recognize voice_input turn_policy".split()
    ),
    *(
        Path("scripts", name)
        for name in "alternate_asr.py models.py streaming_models.py streaming-models.json streaming-requirements.txt".split()
    ),
    Path("results/engineering/preview/streaming/PROTOCOL.md"),
)
PYTHON = Path("workers/pipecat/.venv/bin/python")


def schedule(source, codec, length):
    if source not in SOURCES or codec not in CODECS or length < 1:
        raise ValueError("Unknown corpus")
    offset = (list(SOURCES).index(source) + 2 * CODECS.index(codec)) % len(ARMS)
    group = ARMS[offset:] + ARMS[:offset]
    order = list(range(length))
    return [
        dict(block=i + 1, mode=name, order=order if i < len(ARMS) else order[::-1])
        for i, name in enumerate(group + group[::-1])
    ]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def dependencies():
    paths = [*FILES]
    for name in MODELS:
        paths.extend(Path(p).relative_to(Path.cwd()) for p in check(name).values())
    for name, expected in VERSIONS["v2"][1].items():
        p = Path(".local/models/parakeet-v2") / name
        if sha(p) != expected:
            raise ValueError("Unverified baseline")
        paths.append(p)
    # Record exactly which Python extension and shared driver this process used.
    paths.extend(
        p.relative_to(Path.cwd())
        for p in sorted(RUNTIME.rglob("*"))
        if p.is_file() and p.suffix in {".py", ".so", ".dylib"}
    )
    env = PYTHON.parents[1] / "lib/python3.12/site-packages"
    paths.extend(
        [
            env / "pipecat/audio/vad/silero.py",
            env / "pipecat/audio/vad/data/silero_vad.onnx",
        ]
    )
    return paths


def signals(clips, codec):
    if codec not in CODECS:
        raise ValueError("Invalid codec")
    data = []
    for x in clips:
        signal = variant(x, codec == "PCMU")
        raw = bytes(16000) + signal + bytes(32000)
        # Boundaries always fall between whole packets and whole VAD frames.
        raw += bytes(-len(raw) % math.lcm(640, 1024))
        data.append((raw, len(signal) // 2))
    return data


async def pace(rec, item, mark, turn):
    data, samples = item
    origin = rec.count // 2 + 8000
    start = time.monotonic()
    slip = 0.0
    for i in range(0, len(data), 640):
        target = start + (i + 640) / 32000
        await asyncio.sleep(max(0.0, target - time.monotonic()))
        slip = max(slip, time.monotonic() - target)
        rec.count += 640
        if rec.preview_enabled:
            try:
                rec.preview.put_nowait(data[i : i + 640])
            except asyncio.QueueFull:
                rec._disable("backpressure")
    return trial(rec, start + 0.5, origin, mark, samples, slip, turn)


async def block(spec, data, turns, log):
    mode = spec["mode"]
    rec = Assisted(None, Collector(), None, preview_asr="v2-retry")
    rec.preview_asr = mode  # Reporting label only. The child gets the mode directly.
    first = time.monotonic()
    used = cpu()
    records = []
    try:
        rec.ears = await asyncio.create_subprocess_exec(
            PYTHON,
            "-B",
            "-m",
            "bench.stream_preview",
            mode,
            env=child_env(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        async with asyncio.timeout(30):
            if await rec.ears.stdout.readline() != b"ready\n":
                raise RuntimeError("Private decoder startup failed")
        ready = time.monotonic()
        rec.preview_enabled = True
        rec.preview = asyncio.Queue(30)
        rec.tasks.extend(
            asyncio.create_task(fn) for fn in (rec._feed(), rec._listen(), rec.trace.watch(rec))
        )
        for i in spec["order"]:
            recdata = await pace(rec, data[i], turns[i]["end_ms"], i + 1)
            record = dict(block=spec["block"], load=round(os.getloadavg()[0], 2), **recdata)
            durable(log, record)
            records.append(record)
    finally:
        await rec.close()
    return dict(
        block=spec["block"],
        mode=mode,
        startup_ms=round((ready - first) * 1000, 2),
        wall_s=round(time.monotonic() - first, 2),
        cpu_s=round(cpu() - used, 2),
        load=statistics.median(r["load"] for r in records),
        max_slip_ms=max(r["slip_ms"] for r in records),
        disabled=sum(not r["enabled"] for r in records),
    )


def detail(record, text, previous=None):
    # The age limit applies to a snapshot at receipt. A streaming decoder
    # can legitimately produce a fresh revision during the longer reset.
    r = assess(record, text, tail_samples=16000)
    # A split followed by an empty final segment must not keep an old match.
    latest, all_text = [], []
    for e in record["events"]:
        budget = 160 if e["event"] == "start" else 450
        if not 0 <= e["sent_samples"] - e["sample"] <= budget * 16:
            raise ValueError("Impossible or stale preview")
        if e["sample"] < 0:
            continue
        if e["sample"] > record["samples"] + 16000:
            raise ValueError("Crossed a recording")
        if e["event"] == "start":
            latest = []
        elif e["content"]:
            latest.append(e)
            all_text.append(e)
    if not record["enabled"]:
        latest.clear()
    target = spelling(text)
    stable = None
    for e in reversed(latest):
        if spelling(e["content"]) != target:
            break
        stable = round(e["at_ms"] - record["end_ms"], 2)
    # Canonical spelling is for comparison only. The worker can actually reuse
    # a prompt only if its stricter identity (and hearing evidence) agree.
    previous_time = None
    if previous:
        previous_time = next(
            (
                round(e["at_ms"] - record["end_ms"], 2)
                for e in all_text
                if identity(e["content"]) == identity(previous)
            ),
            None,
        )
    return dict(
        block=record["block"],
        clip=record["id"],
        mode=record["mode"],
        enabled=record["enabled"],
        load=record["load"],
        slip_ms=record["slip_ms"],
        events=r["events"],
        drops=r["drops"],
        retries=r["redecodes"],
        exact_once=r["first"] is not None,
        first=r["first"],
        stable=stable,
        stable_end=stable is not None and stable < 0,
        stable_120=stable is not None and stable < 120,
        early_end=r["early"],
        early_120=r["available_120"],
        revised=r["first"] is not None and stable is None,
        final_exact=stable is not None,
        errors=r["canonical_errors"] if latest else len(target),
        words=len(target),
        primary_match=previous_time,
        primary_early=None if not previous else previous_time is not None and previous_time < 0,
    )


def summaries(rows, length):
    index = {(r["mode"], r["clip"], r["block"] > len(ARMS)): r for r in rows}
    keys = [(i + 1, reverse) for reverse in (False, True) for i in range(length)]
    if len(rows) != len(index) or set(index) != {(m, *k) for m in ARMS for k in keys}:
        raise ValueError("Missing or repeated arm, clip or order")
    data = []
    pairs = []
    for mode in ARMS:
        group = [index[mode, *k] for k in keys]
        data.append(
            dict(
                mode=mode,
                n=len(group),
                **{
                    key: sum(r[key] for r in group)
                    for key in (
                        "enabled",
                        "events",
                        "drops",
                        "retries",
                        "words",
                        "errors",
                        "early_end",
                        "early_120",
                        "exact_once",
                        "revised",
                        "stable_end",
                        "stable_120",
                        "final_exact",
                    )
                },
                primary_early=sum(r["primary_early"] for r in group)
                if group[0]["primary_early"] is not None
                else None,
            )
        )
        for ref in (BASE, "v2-long"):
            if mode == ref or mode == BASE:
                continue
            for metric in ("stable_end", "stable_120", "final_exact", "primary_early"):
                if group[0][metric] is None:
                    continue
                old = {k for k in keys if index[ref, *k][metric]}
                new = {k for k in keys if index[mode, *k][metric]}
                pairs.append(
                    dict(
                        mode=mode,
                        control=ref,
                        metric=metric,
                        n=len(keys),
                        old=len(old),
                        new=len(new),
                        wins=len(new - old),
                        losses=len(old - new),
                        both=len(old & new),
                        neither=len(set(keys) - old - new),
                        won_both_directions=sum(
                            (i, True) in new - old and (i, False) in new - old
                            for i in range(1, length + 1)
                        ),
                        lost_both_directions=sum(
                            (i, True) in old - new and (i, False) in old - new
                            for i in range(1, length + 1)
                        ),
                    )
                )
    return data, pairs


async def run(source, codec, dest):
    manifest = SOURCES[source]
    turns, clips = read_inputs(manifest, 16000)
    turns = turns["turns"]
    files = [*dependencies(), manifest, *(manifest.parent / t["file"] for t in turns)]
    audio = signals(clips, codec)
    order = schedule(source, codec, len(turns))
    originals = [dict(file=t["file"], sha256=sha(manifest.parent / t["file"])) for t in turns]
    previous = [None] * len(turns)
    if source == "public" and codec == "PCM":
        files.extend(LOGS)
        previous = regional((json.loads(s) for p in LOGS for s in p.read_text().splitlines()), originals)
    hashes = {str(path): sha(path) for path in files}
    dest.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(dest / "source.zip", "x", compression=zipfile.ZIP_DEFLATED) as z:
        for name in FILES:
            z.write(name)
    plan = dict(
        source=source,
        codec=codec,
        stream=[digest(d) for d, _ in audio],
        source_digest=sha(dest / "source.zip"),
        hashes=hashes,
        blocks=order,
        decoders=DECODERS,
    )
    (dest / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    with (dest / "observed.jsonl").open("x") as events, (dest / "runtime.jsonl").open("x") as log:
        for spec in order:
            info = await block(spec, audio, turns, events)
            durable(log, info)
            print(info, flush=True)
    if any(sha(Path(p)) != h for p, h in hashes.items()):
        raise ValueError("Inputs or implementation changed")
    data = [json.loads(s) for s in (dest / "observed.jsonl").read_text().splitlines()]
    expected = [(s["mode"], s["block"], i + 1) for s in order for i in s["order"]]
    if [(r["mode"], r["block"], r["id"]) for r in data] != expected:
        raise ValueError("Changed denominator")
    rows = [detail(r, turns[r["id"] - 1]["text"], previous[r["id"] - 1]) for r in data]
    totals, comparisons = summaries(rows, len(turns))
    for filename, values in (
        ("observations", rows),
        ("summary", totals),
        ("paired", comparisons),
        ("blocks", [json.loads(s) for s in (dest / "runtime.jsonl").read_text().splitlines()]),
    ):
        sheet(dest / (filename + ".csv"), values)


if __name__ == "__main__":
    sys.addaudithook(offline)
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", choices=SOURCES)
    cli.add_argument("codec", choices=CODECS)
    cli.add_argument("dest", type=Path)
    opts = cli.parse_args()
    asyncio.run(run(opts.source, opts.codec, opts.dest))
