"""Paced, offline DEVELOPMENT comparison of private 176 and 560 ms resets.

From the repository root:
.venv/bin/python -B -m bench.preview_boundary .local/work/boundary-01
Only unmarked PCM and the arm cross the pipe. No caller-facing decisions.
"""

import argparse
import asyncio
import hashlib
import json
import math
import os
import statistics
import sys
import threading
import time
import zipfile
from functools import partial
from importlib.metadata import version
from itertools import combinations, pairwise
from pathlib import Path

from bench import preview_refresh as base
from bench.preview_refresh import FRAME, INPUTS, PACKET, RATE, digest, ms, sha, sheet, words
from workers.turn_policy import identity

ARMS = (176, 560)
GAPS = (96, 320, 704)
INTACT = (1, 2, 3, 5, 6, 7)
PAIRS = ((8, 9), (9, 10), (10, 8))
MANIFESTS = (
    "2bafc5cb1d693dc88dedc78d830ece81661a94eb649960b4c3f466729e80a7ce",
    "7eae100a2782c747ab49811261895dd307dbe586b669500c02c32d8b980fa275",
)
# The fixtures repeat source clips. A unit is a labelled occurrence, never its text.
CASES = [(0, i, 0) for i in INTACT]
CASES += [(a, b, gap) for i, gap in enumerate(GAPS) for a, b in PAIRS[i:] + PAIRS[:i]]
LEAD, TAIL = 8192, RATE
METHODS = (
    Path(__file__).resolve().relative_to(Path.cwd()),
    Path("bench/preview_refresh.py"),
    Path("results/engineering/preview/boundary/PROTOCOL.md"),
    base.RECOGNIZE,
    Path("workers/check_speech.py"),
    Path("workers/assisted.py"),
    Path("workers/turn_policy.py"),
)
MODEL = Path(".local/models/parakeet-v2")
WEIGHTS = ("tokens.txt", "encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx")


def schedule():
    blocks = []
    for source in (1, 2):
        for direction in (1, -1):
            order = list(range(len(CASES)))[::direction]
            for arm in ARMS[:: direction if source == 1 else -direction]:
                blocks.append(
                    dict(block=len(blocks) + 1, source=source, direction=direction, arm=arm, order=order)
                )
    return blocks


def activity(pcm):
    """First and last 8 ms RMS bins above the worker's minimum energy threshold."""
    import numpy as np

    x = np.frombuffer(pcm, "<i2").astype(float) / 32768
    levels = np.mean(np.pad(x, (0, -len(x) % 128)).reshape(-1, 128) ** 2, axis=1)
    active = np.flatnonzero(levels >= 0.0025**2)
    if not len(active):
        raise ValueError("No measurable speech")
    return int(active[0]) * 128, min(len(x), int(active[-1] + 1) * 128)


def splice(a_end, a_mark, a_size, b_on, gap):
    """Keep the reference end plus available 32 ms margins. Never cut to force a gap."""
    stop = min(a_size, max(a_end, a_mark) + FRAME)
    begin = max(0, b_on - FRAME)
    zeros = max(0, gap * 16 - (stop - a_end) - (b_on - begin))
    return stop, begin, zeros


def payload(clips, turns, order):
    if sorted(order) != list(range(len(CASES))):
        raise ValueError("Missing or repeated case")
    data = bytearray()
    spans = []
    for case in order:
        left, right, gap = CASES[case]
        start = len(data) // 2
        data.extend(bytes(2 * LEAD))
        a_end = a_mark = inserted = trim = None
        signal = clips[right - 1]
        b_on = activity(signal)[0]
        if left:
            prior = clips[left - 1]
            end = activity(prior)[1]
            mark = round(turns[left - 1]["end_ms"] * 16)
            stop, trim, inserted = splice(end, mark, len(prior) // 2, b_on, gap)
            a_mark, a_end = start + LEAD + mark, start + LEAD + end
            data.extend(prior[: 2 * stop])
            data.extend(bytes(2 * inserted))
        origin = len(data) // 2 - (trim or 0)
        on = origin + b_on
        target = origin + round(turns[right - 1]["end_ms"] * 16)
        data.extend(signal[2 * (trim or 0) :])
        data.extend(bytes(2 * TAIL))
        # Constant frame phase across reverse playback. No short final read.
        data.extend(bytes(-len(data) % (2 * math.lcm(FRAME, PACKET))))
        spans.append(
            dict(
                case=case,
                left=left,
                right=right,
                gap=gap,
                start=start,
                stop=len(data) // 2,
                a_end=a_end,
                a_mark=a_mark,
                b_on=on,
                b_mark=target,
                inserted=inserted,
                trim=trim,
                signal_gap_ms=(on - a_end) / 16 if left else None,
            )
        )
    return bytes(data), spans


def forbid_network(event, args):
    if event in {"socket.connect", "socket.bind", "socket.sendto", "socket.getaddrinfo"}:
        raise PermissionError("Offline replay only")


class Meter:
    """Buffer telemetry locally. No per-frame logging or queue changes."""

    def __init__(self, raw):
        self.raw = raw
        self.read_ns = []
        self.hash = hashlib.sha256()
        self.segments = []

    def read(self, size):
        data = self.raw.read(size)
        if data:
            self.read_ns.append(time.monotonic_ns())
            if len(data) != 2 * FRAME:
                raise EOFError("Short frame")
            self.hash.update(data)
        return data

    def observe(self, reader, arm, *args, **kwargs):
        # Read the existing reset counter only on the native generator's end yield.
        # The pinned implementation never changes that counter before yielding.
        gen = reader(*args, question_ms=arm, **kwargs)
        for kind, text in gen:
            quiet = int(gen.gi_frame.f_locals["quiet"]) if kind == "end" else None
            self.segments.append([kind, len(self.read_ns) * FRAME, quiet])
            yield kind, text


def worker(arm):
    from pipecat.audio.vad import silero

    from workers import recognize
    from workers.check_speech import decoder

    if arm not in ARMS or sha(base.RECOGNIZE) != base.PIN:
        raise ValueError("Review the pinned segment telemetry")
    model = decoder("v2", threads=3)
    vad = silero.SileroVADAnalyzer()
    vad.set_sample_rate(RATE)
    meter = Meter(sys.stdin.buffer)
    # Child-local wrapper. Keep native retry, snapshot queue and output protocol.
    recognize.recognize = partial(meter.observe, recognize.recognize, arm)
    path = Path(silero.__file__)
    ready = dict(
        arm=arm,
        recognize=base.PIN,
        python=sys.version,
        vad=sha(path),
        vad_weights=sha(path.parent / "data/silero_vad.onnx"),
        versions={k: version(k) for k in ("pipecat-ai", "sherpa-onnx", "onnxruntime", "numpy")},
    )
    print(json.dumps(ready), flush=True)
    before = time.process_time_ns()
    recognize.private_preview(meter, model, vad, sys.stdout, timed=True, retry_empty=True)
    if any("decode_latest" in t.name for t in threading.enumerate()):
        raise TimeoutError("Native decoder did not drain")
    print(
        json.dumps(
            dict(
                cpu_ns=time.process_time_ns() - before,
                total_cpu_ns=time.process_time_ns(),
                read_ns=meter.read_ns,
                segments=meter.segments,
                stream_sha256=meter.hash.hexdigest(),
            )
        ),
        flush=True,
    )


def command(arm):
    return [
        "workers/pipecat/.venv/bin/python",
        "-B",
        "-m",
        "bench.preview_boundary",
        "--worker",
        str(arm),
    ]


async def collect(pcm, arm, log):
    start = time.monotonic_ns()
    child = await asyncio.create_subprocess_exec(
        *command(arm),
        env=base.child_env(),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=log,
        limit=8 * 1024 * 1024,
    )
    listener = None
    try:
        ready = json.loads(await asyncio.wait_for(child.stdout.readline(), timeout=90))
        if ready.pop("arm") != arm or ready["recognize"] != base.PIN:
            raise RuntimeError("Wrong decoder arm or source")
        startup = time.monotonic_ns() - start
        sent, events, loads = [], [], []

        async def listen():
            while line := await child.stdout.readline():
                at = time.monotonic_ns() - origin
                item = json.loads(line)
                if isinstance(item, dict):
                    return item
                events.append(base.receipt(item, len(sent) * PACKET, at))
            raise EOFError("No end-of-stream report")

        origin = time.monotonic_ns()
        listener = asyncio.create_task(listen())
        for i in range(0, len(pcm), 2 * PACKET):
            due = origin + (i // 2 + PACKET) * 62500
            await asyncio.sleep(max(0, (due - time.monotonic_ns()) / 1e9))
            if listener.done():
                await listener
                raise RuntimeError("Premature EOF")
            sent.append(time.monotonic_ns() - origin)
            child.stdin.write(pcm[i : i + 2 * PACKET])
            if len(sent) % 50 == 1:
                loads.append([len(sent) * PACKET, os.getloadavg()[0]])
            await asyncio.wait_for(child.stdin.drain(), timeout=0.4)
        child.stdin.close()
        result = await asyncio.wait_for(listener, timeout=20)
        if await asyncio.wait_for(child.wait(), timeout=10) != 0:
            raise RuntimeError("Decoder failed. See worker.log")
        result["read_ns"] = [t - origin for t in result["read_ns"]]
        return dict(
            ready=ready,
            startup_ns=startup,
            origin_ns=origin,
            events=events,
            sent_ns=sent,
            loads=loads,
            **result,
        )
    finally:
        if listener:
            listener.cancel()
            await asyncio.gather(listener, return_exceptions=True)
        if child.returncode is None:
            try:
                child.kill()
            except ProcessLookupError:
                pass
            await child.wait()


def stamp(times, sample, step=PACKET):
    if not 0 < sample <= len(times) * step:
        raise ValueError("Sample outside stream")
    return times[(sample - 1) // step]


def validate(record, expected_hash, samples):
    sent, read = record["sent_ns"], record["read_ns"]
    if (
        record["stream_sha256"] != expected_hash
        or len(sent) * PACKET != samples
        or len(read) * FRAME != samples
        or not record["loads"]
    ):
        raise ValueError("Changed or lost PCM")
    if sent != sorted(sent) or read != sorted(read):
        raise ValueError("Nonmonotonic clocks")
    if any(t < stamp(sent, i * FRAME) for i, t in enumerate(read, 1)):
        raise ValueError("Read before send")
    starts = []
    active = False
    last = 0
    for kind, sample, quiet in record["segments"]:
        if sample % FRAME or not last <= sample <= samples or sample <= 0:
            raise ValueError("Invalid VAD sample")
        if kind == "start" and quiet is None and not active:
            starts.append(sample)
            active = True
        elif kind == "end" and active and quiet is not None and quiet >= record["arm"] and not quiet % 8:
            active = False
        else:
            raise ValueError("Wrong quiet clock")
        last = sample
    if active:
        raise ValueError("Unterminated final segment")
    if starts != [e["sample"] for e in record["events"] if e["kind"] == "start"]:
        raise ValueError("Missing start")
    last = 0
    for e in record["events"]:
        t, sample = e["arrival_ns"], e["sample"]
        item = [e["kind"], e["text"], sample]
        if (
            e != base.receipt(item, e["sent"], t)
            or not last <= t
            or not stamp(read, sample, FRAME) <= t
            or e["sent"] % PACKET
            or stamp(sent, e["sent"]) > t
            or (e["sent"] < samples and stamp(sent, e["sent"] + 1) < t)
        ):
            raise ValueError("Noncausal update")
        last = t


def exclusive_pairs(text, other):
    """Ordered reference anchors that can never be licensed by the other target."""
    tokens = [w for w in text if len(w) >= 4 and w not in other]
    result = {(u, v) for u, v in combinations(tokens, 2) if u != v}
    if not result:
        raise ValueError("Insufficient distinct exclusive anchors")
    return result


def mixed(tokens, left, right):
    """Two disjoint in-order witnesses in ONE update, allowing intervening errors."""
    seen = set()
    for i, w in enumerate(tokens):
        if any((u, w) in left for u in seen):
            return any(pair in right for pair in combinations(tokens[i + 1 :], 2))
        seen.add(w)
    return False


def score(record, span, turns):
    start, stop = span["start"], span["stop"]
    left, right = span["left"], span["right"]
    on, mark = span["b_on"], span["b_mark"]
    sent, read = record["sent_ns"], record["read_ns"]
    updates = [e for e in record["events"] if start < e["sample"] <= stop]
    fresh = [e for e in updates if e["kind"] == "partial" and not e["dropped"]]
    events = [(e, words(e["text"])) for e in fresh if on < e["sample"]]
    segments = [(k, s, q) for k, s, q in record["segments"] if start < s <= stop]
    starts = [s for k, s, _ in segments if k == "start"]
    target = turns[right - 1]["text"]
    expected = words(target)
    final = next((e["text"] for e, _ in reversed(events) if starts and e["sample"] >= starts[-1]), "")
    hit = next((e for e, tokens in events if tokens == expected), None)
    elapsed = hit["arrival_ns"] - mark * 62500 if hit else None
    actual = hit["arrival_ns"] - stamp(read, mark, FRAME) if hit else None
    reset = shared_segment = mixture = full_join = left_exact = both_clean = None
    mixed_final = first_mixed = received_gap = reset_quiet = None
    if left:
        prior = words(turns[left - 1]["text"])
        a = exclusive_pairs(prior, expected)
        b = exclusive_pairs(expected, prior)
        # A delayed A-only update produced before the new audio remains an A update.
        left_exact = any(
            e["sample"] <= on and e["arrival_ns"] < stamp(sent, on + 1) and words(e["text"]) == prior
            for e in fresh
        )
        contaminated = [e for e, tokens in events if mixed(tokens, a, b)]
        mixture = bool(contaminated)
        mixed_final = mixed(words(final), a, b)
        if contaminated:
            first_mixed = ms(contaminated[0]["arrival_ns"] - stamp(sent, on + 1))
        full_join = any(tokens == prior + expected for _, tokens in events)
        a_end = span["a_end"]
        received_gap = ms(stamp(read, on + 1, FRAME) - stamp(read, a_end, FRAME))
        resets = [q for k, s, q in segments if k == "end" and a_end <= s <= on]
        shared_segment = any(
            first[0] == "start" and first[1] <= a_end and last[0] == "end" and last[1] > on
            for first, last in pairwise(segments)
        )
        both_clean = left_exact and bool(hit) and not mixture
        reset = bool(resets)
        reset_quiet = resets[0] if resets else None
    return dict(
        source=record["source"],
        block=record["block"],
        direction=record["direction"],
        arm=record["arm"],
        **span,
        segments=len(starts),
        no_text=not events,
        drops=sum(e["dropped"] for e in updates),
        retries=sum(e["kind"] == "redecode" for e in updates),
        read_gap_ms=received_gap,
        reset=reset,
        reset_quiet_ms=reset_quiet,
        shared_segment=shared_segment,
        both_clean=both_clean,
        left_exact=left_exact,
        mixed=mixture,
        mixed_final=mixed_final,
        full_join=full_join,
        first_mixed_ms=first_mixed,
        matched=bool(hit),
        final_exact=words(final) == expected,
        identity_match=any(identity(e["text"]) == identity(target) for e, _ in events),
        first_ms=ms(elapsed) if hit else None,
        first_received_ms=ms(actual) if hit else None,
        first_sent_ms=ms(hit["arrival_ns"] - stamp(sent, mark)) if hit else None,
        first_sample_ms=(hit["sample"] - mark) / 16 if hit else None,
        early=bool(hit and elapsed < 0),
        by120=bool(hit and elapsed <= 120_000_000),
        received_by120=bool(hit and actual <= 120_000_000),
        lost=bool(hit and words(final) != expected),
        final=final,
    )


def paired(rows):
    fields = ("source", "direction", "case")
    index = {tuple(r[k] for k in fields) + (r["arm"],): r for r in rows}
    keys = [(s, d, c) for s in (1, 2) for d in (1, -1) for c in range(len(CASES))]
    if len(index) != len(rows) or set(index) != {k + (a,) for k in keys for a in ARMS}:
        raise ValueError("Duplicate or missing paired occurrence")
    pairs = []
    for key in keys:
        a, b = (index[key + (arm,)] for arm in ARMS)
        if any(a[k] != b[k] for k in ("left", "right", "gap", "start", "stop", "b_mark", "b_on")):
            raise ValueError("Mismatched occurrences")
        row = {k: a[k] for k in (*fields, "left", "right", "gap")}
        for metric in (
            "reset",
            "shared_segment",
            "both_clean",
            "left_exact",
            "mixed",
            "mixed_final",
            "full_join",
            "matched",
            "early",
            "by120",
            "received_by120",
            "final_exact",
            "lost",
            "identity_match",
        ):
            for arm, item in zip(ARMS, (a, b), strict=True):
                row[f"{metric}_{arm}"] = item[metric]
        row["earlier_ms"] = (
            round(a["first_ms"] - b["first_ms"], 3) if a["matched"] and b["matched"] else None
        )
        pairs.append(row)
    return pairs


def summarize(pairs):
    """Disclose repeated plays and script-level heterogeneity without pooling endpoints."""
    summary = []
    for gap in (0, *GAPS):
        group = [r for r in pairs if r["gap"] == gap]
        metrics = ["matched", "by120", "early", "received_by120", "final_exact", "identity_match"]
        if gap:
            metrics.extend(
                [
                    "shared_segment",
                    "both_clean",
                    "left_exact",
                    "mixed",
                    "mixed_final",
                    "full_join",
                    "reset",
                ]
            )
        for metric in metrics:
            a, b = (f"{metric}_{arm}" for arm in ARMS)
            new = [r for r in group if not r[a] and r[b]]
            lost = [r for r in group if r[a] and not r[b]]
            summary.append(
                dict(
                    kind="independent" if gap else "intact",
                    gap=gap,
                    metric=metric,
                    pairs=len(group),
                    scripts=len({r["case"] for r in group}),
                    n176=sum(r[a] for r in group),
                    n560=sum(r[b] for r in group),
                    added=len(new),
                    removed=len(lost),
                    both=sum(r[a] and r[b] for r in group),
                    neither=sum(not r[a] and not r[b] for r in group),
                    scripts_added=len({r["case"] for r in new}),
                    scripts_removed=len({r["case"] for r in lost}),
                )
            )
    return summary


def diagnostics(record):
    sent, read = record["sent_ns"], record["read_ns"]
    return dict(
        block=record["block"],
        source=record["source"],
        arm=record["arm"],
        direction=record["direction"],
        startup_ms=ms(record["startup_ns"]),
        child_cpu_ms=ms(record["total_cpu_ns"]),
        stream_cpu_ms=ms(record["cpu_ns"]),
        median_load=statistics.median(x[1] for x in record["loads"]),
        peak_slip_ms=ms(max(t - i * 20_000_000 for i, t in enumerate(sent, 1))),
        peak_read_delay_ms=ms(max(t - stamp(sent, i * FRAME) for i, t in enumerate(read, 1))),
        max_packet_interval_ms=ms(max(b - a for a, b in pairwise(sent))),
        events=len(record["events"]),
        drops=sum(e["dropped"] for e in record["events"]),
    )


def report(records, blocks, labels, dest):
    rows = []
    for record, block, spec in zip(records, blocks, schedule(), strict=True):
        if (
            any(block[k] != v for k, v in spec.items())
            or [s["case"] for s in block["spans"]] != spec["order"]
            or any((s["left"], s["right"], s["gap"]) != CASES[s["case"]] for s in block["spans"])
        ):
            raise ValueError("Changed fixture labels or order")
        for s in block["spans"]:
            bounds = [k for k, n, _ in record["segments"] if s["start"] < n <= s["stop"]]
            if bounds and (bounds[0] != "start" or bounds[-1] != "end"):
                raise ValueError("Unisolated fixture")
        if any(record[k] != v for k, v in block.items()) or record["ready"] != records[0]["ready"]:
            raise ValueError("Changed schedule or decoder runtime")
        validate(record, block["pcm_sha256"], block["spans"][-1]["stop"])
        rows.extend(score(record, s, labels[block["source"]]) for s in block["spans"])
    for a, b in zip(blocks[::2], blocks[1::2], strict=True):
        if a["pcm_sha256"] != b["pcm_sha256"] or a["spans"] != b["spans"]:
            raise ValueError("Changed PCM within pair")
    pairs = paired(rows)
    sheet(dest / "blocks.csv", [diagnostics(r) for r in records])
    sheet(dest / "cases.csv", rows)
    sheet(dest / "paired.csv", pairs)
    sheet(dest / "summary.csv", summarize(pairs))


async def run(dest):
    if not dest.resolve().is_relative_to(Path(".local/work").resolve()):
        raise ValueError("Use a new private directory under .local/work")
    if sha(base.RECOGNIZE) != base.PIN:
        raise ValueError("Review worker telemetry before replay")
    audio = {}
    labels = {}
    files = [*METHODS, *(MODEL / name for name in WEIGHTS)]
    for i, manifest in enumerate(INPUTS, 1):
        if manifest.resolve() != Path.cwd() / manifest or sha(manifest) != MANIFESTS[i - 1]:
            raise ValueError("Expected fixed development inputs")
        files.extend([manifest, *(manifest.parent / f"{j:02}.flac" for j in range(1, 11))])
    if any(path.is_symlink() for path in files):
        raise ValueError("No symlinked inputs")
    hashes = {str(path): sha(path) for path in files}
    for i, manifest in enumerate(INPUTS, 1):
        audio[i], _ = base.load_pcm(manifest)
        labels[i] = json.loads(manifest.read_text())["turns"]
    blocks = schedule()
    streams = {}
    for block in blocks:
        i, direction = block["source"], block["direction"]
        if (i, direction) not in streams:
            streams[i, direction] = payload(audio[i], labels[i], block["order"])
        pcm, spans = streams[i, direction]
        block.update(spans=spans, pcm_sha256=digest(pcm))
    dest.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(dest / "methods.zip", "x") as bundle:
        for path in METHODS:
            bundle.write(path)
    plan = dict(
        blocks=blocks,
        hashes=hashes,
        methods_sha256=sha(dest / "methods.zip"),
        model="v2-retry",
        threads=3,
        rate=RATE,
        packet=PACKET,
        frame=FRAME,
        python=sys.version,
        versions={k: version(k) for k in ("numpy", "scipy", "soundfile")},
        child_env=base.child_env(),
        commands=[command(a) for a in ARMS],
        clips={i: [digest(c) for c in clips] for i, clips in audio.items()},
    )
    (dest / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    with (dest / "observed.jsonl").open("x") as out, (dest / "worker.log").open("x") as log:
        for block in blocks:
            pcm, _ = streams[block["source"], block["direction"]]
            actual = await collect(pcm, block["arm"], log)
            record = {**block, **actual}
            print(json.dumps(record, separators=(",", ":")), file=out, flush=True)
            validate(record, block["pcm_sha256"], len(pcm) // 2)
            print(diagnostics(record), flush=True)
    if any(sha(p) != hashes[str(p)] for p in files):
        raise ValueError("Sources, weights or fixtures changed")
    records = [json.loads(line) for line in (dest / "observed.jsonl").read_text().splitlines()]
    report(records, blocks, labels, dest)


if __name__ == "__main__":
    os.umask(0o077)
    sys.addaudithook(forbid_network)
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        worker(int(sys.argv[2]))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("dest", type=Path)
        asyncio.run(run(parser.parse_args().dest))
