"""Paced DEVELOPMENT comparison of two private v2-retry queues.

Run from the repository root with .venv/bin/python -B -m bench.preview_refresh
runs/inputs/challenge-1/clean/input.json .local/work/refresh-01 --threads 1

Each block gets a new process, one warm decoder and continuous unmarked PCM.
Refresh replaces the audio of a waiting periodic job only. There is no primary
connection or permission to speak. The parent clocks first matching text against
the nominal reference end. The results do not measure answer or speech timing.

observed.jsonl stores frame and queue telemetry. Timings ending in _ns on
child jobs use the first received VAD frame as origin. Arrival times use the
parent's start of pacing. Match times ending in _ms are relative to speech end.
summary.csv counts four blocks. comparison.csv includes misses and separates
new matches from losses over two orderings of the same ten recordings.
"""

import argparse
import ast
import asyncio
import csv
import hashlib
import json
import math
import os
import re
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path

RATE = 16000
FRAME = 512  # VAD samples, 32 ms
PACKET = 320  # paced samples, 20 ms
LEAD, TAIL = 8000, 16000
ARMS = ("original", "refresh")
INPUTS = tuple(Path(f"runs/inputs/challenge-{i}/clean/input.json") for i in (1, 2))
RECOGNIZE = Path("workers/recognize.py")
# The optional live control channel is absent on both preview arms.
PIN = "e9aa5d5d71d5c4faff21de39d4ea1966b68c07050b1990792967068b133c765e"
THREAD_VARS = (
    "OPENBLAS_NUM_THREADS",
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "BLIS_NUM_THREADS",
)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def schedule(n):
    if n < 2:
        raise ValueError("Need repeated recordings")
    return [
        dict(
            block=i,
            arm=arm,
            pair=1 if i <= 2 else 2,
            order=list(range(1, n + 1)) if i <= 2 else list(range(n, 0, -1)),
        )
        for i, arm in enumerate(("original", "refresh", "refresh", "original"), 1)
    ]


@dataclass
class Job:
    audio: tuple
    row: dict


class Probe:
    """The reader and decoder share only the worker's original condition lock."""

    def __init__(self, raw, arm):
        if arm not in ARMS:
            raise ValueError("Unknown queue")
        self.raw, self.arm = raw, arm
        self.hasher = hashlib.sha256()
        self.sample = 0
        self.jobs, self.frames, self.segments = [], [], []
        self.origin = self.cpu = None

    def now(self):
        return time.monotonic_ns() - self.origin

    def read(self, size):
        chunk = self.raw.read(size)
        if self.origin is None:
            self.origin, self.cpu = time.monotonic_ns(), time.process_time_ns()
        if len(chunk) not in (0, FRAME * 2):
            raise EOFError("Expected whole VAD frames")
        self.hasher.update(chunk)
        self.sample += len(chunk) // 2
        return chunk

    def vad(self, confidence):
        # Silero can return one value in a (1, 1) array. Reject ambiguous
        # vectors while retaining plain floats from the test VAD.
        if hasattr(confidence, "item"):
            confidence = confidence.item()
        self.frames.append(
            dict(
                sample=self.sample,
                ns=self.now(),
                cpu_ns=time.process_time_ns() - self.cpu,
                confidence=float(confidence),
            )
        )

    def active(self, quiet, tentative, proposal, dropping, since_decode, length):
        self.frames[-1].update(
            quiet_ms=quiet,
            tentative=bool(tentative),
            proposed=proposal is not None,
            dropping=bool(dropping),
            since_decode=since_decode,
            blocks=length,
        )

    def finish(self, job, reason):
        if job is not None:
            job.row.update(status=reason, terminal_ns=self.now())

    def offer(self, pending, turn, audio, sample, reason):
        self.finish(pending, "replaced")
        if sample != self.sample:
            raise ValueError("Incorrect capture clock")
        row = dict(
            id=len(self.jobs),
            segment=turn,
            reason=reason,
            queued_ns=self.now(),
            original=sample,
            sample=sample,
            samples=len(audio) * FRAME,
            updates=[],
            eligible_ticks=0,
            status="waiting",
        )
        self.jobs.append(row)
        return Job(tuple(audio), row)

    def refresh(self, job, turn, audio, sample):
        if job is None:
            return
        row = job.row
        if (
            row["reason"] != "periodic"
            or row["segment"] != turn
            or sample != self.sample
            or row["status"] != "waiting"
            or not 0 < sample - row["original"] < 4 * FRAME
        ):
            return
        # No gap, reset, replay, or change of window origin is a refresh.
        n = len(job.audio)
        if (
            len(audio) <= n
            or sample - row["sample"] != FRAME * (len(audio) - n)
            or audio[0] is not job.audio[0]
            or audio[n - 1] is not job.audio[-1]
        ):
            return
        row["eligible_ticks"] += 1
        if self.arm == "refresh":
            job.audio = tuple(audio)
            row.update(sample=sample, samples=len(audio) * FRAME)
            row["updates"].append(dict(sample=sample, ns=self.now()))

    def take(self, job):
        row = job.row
        row.update(taken_ns=self.now(), taken_at_sample=self.sample, status="running")
        return row["segment"], job.audio, row["sample"]

    def decoded(self, job, text, retry=False):
        job.row.update(finished_ns=self.now(), finished_at_sample=self.sample, text=text, retry=retry)
        if not retry:
            job.row.update(first_finished_ns=job.row["finished_ns"], first_blank=not text)

    def result(self):
        if any(j["status"] in ("waiting", "running") for j in self.jobs):
            raise RuntimeError("Incomplete queue trace")
        return dict(
            samples=self.sample,
            stream_sha256=self.hasher.hexdigest(),
            wall_ns=self.now(),
            cpu_ns=time.process_time_ns() - self.cpu,
            jobs=self.jobs,
            frames=self.frames,
            segments=self.segments,
        )


def once(src, anchor, replacement):
    if src.count(anchor) != 1:
        raise ValueError(f"Unexpected instrumentation site: {anchor}")
    return src.replace(anchor, replacement)


def instrument(source, namespace, probe):
    """Compile just two pinned functions into a private namespace.

    Preserve both conditions' VAD, deduplication, retry and latest-only queue.
    The sole policy difference lives in Probe.refresh. No monkeypatching.
    """
    if digest(source) != PIN:
        raise ValueError("Changed recognizer source. Review the probe before running.")
    src = source.decode()
    functions = {
        n.name: ast.get_source_segment(src, n)
        for n in ast.parse(src).body
        if isinstance(n, ast.FunctionDef) and n.name in {"recognize", "private_preview"}
    }
    reader, queue = functions["recognize"], functions["private_preview"]
    reader = once(
        reader,
        "confidence = vad.voice_confidence(block)",
        "confidence = vad.voice_confidence(block)\n        _p.vad(confidence)",
    )
    # Forward the audit label through the shared snapshot helper. Only the
    # private preview runs here, so the timed primary cache remains disabled.
    reader = once(reader, "def snapshot():", "def snapshot(reason='boundary'):")
    reader = once(reader, "reading = decode(recognizer, audio)", "reading = decode(recognizer, audio, reason)")
    for name, reason in (
        ("partial", "'periodic'"),
        ("proposal", "'tentative' if tentative else 'quiet'"),
        ("current", "'confirm'"),
    ):
        reader = once(
            reader,
            f"{name} = with_prefix(snapshot())",
            f"{name} = with_prefix(snapshot({reason}))",
        )
    anchor = "if proposal is None and (quiet >="
    reader = once(
        reader,
        anchor,
        """_p.active(quiet, tentative, proposal, dropping, since_decode, len(audio))
        if (preview and 15 <= len(audio) < 625 and len(audio) % 4 and quiet < 16
                and proposal is None and not tentative and not dropping and since_decode >= 3):
            decode.refresh(audio)
        """
        + anchor,
    )

    queue = once(queue, "def schedule(_, audio):", "def schedule(_, audio, reason='boundary'):")
    queue = once(
        queue,
        "pending = (segment,tuple(audio),capture.received // 2)",
        "pending = _p.offer(pending, segment, audio, capture.received // 2, reason)",
    )
    queue = once(
        queue,
        "    def has_work():",
        """    def refresh(audio):
        with state:
            _p.refresh(pending, segment, audio, capture.received // 2)
    schedule.refresh = refresh

    def has_work():""",
    )
    queue = once(
        queue,
        "turn, audio, sample = pending",
        "job = pending\n                    turn, audio, sample = _p.take(job)",
    )
    queue = once(
        queue,
        "if not text and retry_empty:",
        "_p.decoded(job, text)\n                if not text and retry_empty:",
    )
    for test, why in (
        ("turn != segment or pending is not None", "superseded_blank"),
        ("timed and capture.received // 2 - sample > 7200", "stale_blank"),
    ):
        queue = once(
            queue,
            f"if {test}:\n                            continue",
            f"if {test}:\n                            _p.finish(job, '{why}')\n                            continue",
        )
    anchor = "text = transcribe(model, dither_copy(audio)).strip()"
    queue = once(queue, anchor, anchor + "\n                    _p.decoded(job, text, retry=True)")
    queue = once(
        queue,
        "prior=(turn,text)",
        """prior=(turn,text)
                        _p.finish(job, "published")
                    else:
                        _p.finish(job, "old_segment" if turn != segment else "duplicate" if text else "blank")""",
    )
    queue = once(
        queue,
        '            if event=="start":',
        """            _p.segments.append([event, capture.received // 2])
            if event=="start":""",
    )
    queue = once(queue, "segment+=1", 'segment+=1\n                    _p.finish(pending, "reset")')
    queue = once(
        queue,
        "thread.join(timeout=1)",
        """thread.join(timeout=1)
        if thread.is_alive():
            raise TimeoutError("Decoder failed to finish within original join timeout")""",
    )
    scope = dict(namespace, _p=probe)
    exec(compile(reader + "\n\n" + queue, "<private-preview-probe>", "exec"), scope)
    return scope["private_preview"]


def exercise(raw, model, vad, output, arm, *, ready=None):
    from workers import recognize

    probe = Probe(raw, arm)
    run = instrument(RECOGNIZE.read_bytes(), vars(recognize), probe)
    if ready is not None:
        print(json.dumps(ready), file=output, flush=True)
    run(probe, model, vad, output, timed=True, retry_empty=True)
    return probe.result()


def worker(arm, threads):
    """Only this child imports any acoustic runtime."""
    from importlib.metadata import version

    import numpy as np
    from pipecat.audio.vad import silero

    from workers.check_speech import decoder
    from workers.recognize import transcribe

    def fresh_vad():
        vad = silero.SileroVADAnalyzer()
        vad.set_sample_rate(RATE)
        return vad

    start = time.monotonic_ns()
    model = decoder("v2", threads=threads)
    loaded = time.monotonic_ns()
    transcribe(model, [np.zeros(RATE, dtype=np.float32)])
    fresh_vad().voice_confidence(bytes(FRAME * 2))
    vad = fresh_vad()
    warmed = time.monotonic_ns()
    path = Path(silero.__file__)
    ready = dict(
        load_ns=loaded - start,
        warm_ns=warmed - loaded,
        recognize=sha(RECOGNIZE),
        versions={k: version(k) for k in ("pipecat-ai", "sherpa-onnx", "onnxruntime", "numpy")},
        vad=sha(path),
        vad_weights=sha(path.parent / "data/silero_vad.onnx"),
    )
    report = exercise(sys.stdin.buffer, model, vad, sys.stdout, arm, ready=ready)
    print(json.dumps(report, separators=(",", ":")), flush=True)


def load_pcm(manifest):
    import numpy as np
    import soundfile as sf
    from scipy.signal import resample_poly

    if manifest not in INPUTS or manifest.is_symlink():
        raise ValueError("Use one of the development clean challenge manifests")
    turns = json.loads(manifest.read_text())["turns"]
    if len(turns) != 10:
        raise ValueError("Expected ten recordings")
    clips, files = [], []
    for turn in turns:
        path = manifest.parent / turn["file"]
        if (
            path.name != turn["file"]
            or path.is_symlink()
            or path.suffix != ".flac"
            or path.resolve().parent != manifest.parent.resolve()
        ):
            raise ValueError("Expected a sibling development recording")
        data, rate = sf.read(path, dtype="float32")
        if (
            data.ndim != 1
            or not np.isfinite(data).all()
            or not 0 < len(data) <= 30 * rate
            or not 0 < turn["end_ms"] <= 1000 * len(data) / rate
        ):
            raise ValueError("Invalid audio or mark")
        data = resample_poly(data, RATE, rate)
        clips.append(np.clip(np.rint(data * 32768), -32768, 32767).astype("<i2").tobytes())
        files.append(path)
    return clips, files


def payload(clips, order):
    if sorted(order) != list(range(1, len(clips) + 1)):
        raise ValueError("Invalid replay order")
    pcm = bytearray()
    spans = []
    for i in order:
        signal = clips[i - 1]
        if not signal or len(signal) % 2:
            raise ValueError("Invalid PCM16")
        start = len(pcm) // 2
        pcm.extend(bytes(2 * LEAD))
        pcm.extend(signal)
        pcm.extend(bytes(2 * TAIL))
        pcm.extend(bytes(-len(pcm) % (PACKET * 2)))
        spans.append(dict(turn=i, start=start, origin=start + LEAD, stop=len(pcm) // 2))
    # The decoder never sees a short read or a reset between recordings.
    pcm.extend(bytes(-len(pcm) % (math.lcm(FRAME, PACKET) * 2)))
    spans[-1]["stop"] = len(pcm) // 2
    return bytes(pcm), spans


def child_env():
    return dict(
        PATH=os.defpath,
        PYTHONNOUSERSITE="1",
        PYTHON_DOTENV_DISABLED="1",
        **dict.fromkeys(THREAD_VARS, "1"),
    )


def command(arm, threads):
    if arm not in ARMS or threads not in (1, 3):
        raise ValueError("Invalid decoder configuration")
    return [
        "workers/pipecat/.venv/bin/python",
        "-B",
        "-m",
        "bench.preview_refresh",
        "--worker",
        arm,
        str(threads),
    ]


def receipt(item, sent, at_ns):
    kind, text, sample = item
    if kind not in ("partial", "start", "redecode") or not 0 < sample <= sent or sample % FRAME:
        raise ValueError("Unexpected event or future sample")
    age = (sent - sample) / 16
    # As in Assisted._fresh. No intervening primary queue in this sink.
    return dict(
        kind=kind,
        text=text,
        sample=sample,
        sent=sent,
        arrival_ns=at_ns,
        age_ms=age,
        dropped=age > (160 if kind == "start" else 450) and kind != "redecode",
    )


async def collect(pcm, arm, threads, stderr):
    """Parent receives live transcripts before the buffered diagnostic report."""
    invoked = time.monotonic_ns()
    p = await asyncio.create_subprocess_exec(
        *command(arm, threads),
        env=child_env(),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=stderr,
        limit=32 * 1024 * 1024,
    )
    listener = None
    try:
        line = await asyncio.wait_for(p.stdout.readline(), timeout=90)
        if not line:
            raise RuntimeError("Worker failed to start. See worker.log")
        ready = json.loads(line)
        ready["startup_ns"] = time.monotonic_ns() - invoked
        if ready["recognize"] != PIN:
            raise ValueError("Worker pinned source mismatch")
        sent = 0
        events = []
        slips = []

        async def listen():
            while line := await p.stdout.readline():
                arrived = time.monotonic_ns() - origin
                item = json.loads(line)
                if isinstance(item, dict):
                    return item
                events.append(receipt(item, sent, arrived))
            raise EOFError("Missing final diagnostic report")

        origin = time.monotonic_ns()
        listener = asyncio.create_task(listen())
        for i in range(0, len(pcm), 2 * PACKET):
            due = origin + (i // 2 + PACKET) * 62500
            await asyncio.sleep(max(0, (due - time.monotonic_ns()) / 1e9))
            if listener.done():
                await listener
                raise RuntimeError("Worker terminated before input finished")
            p.stdin.write(pcm[i : i + PACKET * 2])
            sent += PACKET
            slips.append(time.monotonic_ns() - due)
            await asyncio.wait_for(p.stdin.drain(), timeout=0.4)
        p.stdin.close()
        report = await asyncio.wait_for(listener, timeout=20)
        if await asyncio.wait_for(p.wait(), timeout=10) != 0:
            raise RuntimeError("Worker exited unsuccessfully. See worker.log")
        if (
            report["samples"] * 2 != len(pcm)
            or report["stream_sha256"] != digest(pcm)
            or [f["sample"] for f in report["frames"]] != list(range(FRAME, sent + 1, FRAME))
        ):
            raise ValueError("Lost or changed PCM")
        return dict(ready=ready, events=events, slips_ns=slips, **report)
    finally:
        if listener:
            listener.cancel()
            await asyncio.gather(listener, return_exceptions=True)
        if p.returncode is None:
            try:
                p.kill()
            except ProcessLookupError:
                pass
            await p.wait()


def signature(record):
    """Verify that both policies received the same PCM and scheduled the same jobs."""
    return (
        record["stream_sha256"],
        record["segments"],
        [(j["segment"], j["original"], j["reason"]) for j in record["jobs"]],
        [
            (f.get("quiet_ms"), f.get("tentative"), f.get("dropping"), f.get("proposed"))
            for f in record["frames"]
        ],
    )


def validate(record):
    """Reject a missing publication, a changed gate, or a false sample stamp."""
    jobs = record["jobs"]
    published = [(j["sample"], j["text"]) for j in jobs if j["status"] == "published"]
    received = [(e["sample"], e["text"]) for e in record["events"] if e["kind"] == "partial"]
    if published != received:
        raise ValueError("Decoder publications differ from receipt log")
    for job in jobs:
        samples = [job["original"], *(u["sample"] for u in job["updates"])]
        if samples[-1] != job["sample"] or samples != sorted(set(samples)):
            raise ValueError("Incorrect queue sample stamp")
        if job["updates"] and (
            record["arm"] != "refresh"
            or job["reason"] != "periodic"
            or samples[-1] - samples[0] >= 4 * FRAME
        ):
            raise ValueError("Changed protected job")
        for sample in samples[1:]:
            f = record["frames"][sample // FRAME - 1]
            if (
                f["sample"] != sample
                or f["blocks"] % 4 == 0
                or f["quiet_ms"] >= 16
                or f["tentative"]
                or f["proposed"]
                or f["dropping"]
                or f["since_decode"] < 3
            ):
                raise ValueError("Refresh crossed a VAD guard")
        if "taken_ns" in job and (
            job["taken_at_sample"] < samples[-1]
            or not job["queued_ns"] <= job["taken_ns"] <= job["finished_ns"] <= job["terminal_ns"]
        ):
            raise ValueError("Noncausal decoder trace")


def words(text):
    # Same lexical score as bench.transcription.words without loading any cloud stack.
    return re.findall(r"\w+(?:'\w+)*", text.casefold().replace("’", "'"))


def ms(ns):
    return round(ns / 1e6, 3)


def score(record, span, turn):
    """Match only after collection. Negative times precede the nominal reference end."""
    from workers.turn_policy import identity

    start, stop, origin = span["start"], span["stop"], span["origin"]
    end = origin / 16 + turn["end_ms"]
    target = turn["text"]
    if not words(target) or not identity(target):
        raise ValueError("Empty reference")
    jobs = [j for j in record["jobs"] if start < j["original"] <= stop]
    ran = [j for j in jobs if "taken_ns" in j]
    events = [e for e in record["events"] if start < e["sample"] <= stop]
    starts = [s for k, s in record["segments"] if k == "start" and start < s <= stop]
    drafts = [e for e in events if e["kind"] == "partial" and not e["dropped"]]
    # Do not let an earlier VAD fragment stand in for the last fragment.
    final = next((e["text"] for e in reversed(drafts) if starts and e["sample"] >= starts[-1]), "")
    slips = record["slips_ns"][start // PACKET : stop // PACKET]
    end_packet = math.ceil(end / 20) - 1
    row = dict(
        block=record["block"],
        pair=record["pair"],
        arm=record["arm"],
        turn=span["turn"],
        segments=len(starts),
        split=len(starts) > 1,
        no_start=not starts,
        no_text=not drafts,
        final=final,
        no_final=not final,
        drops=sum(e["dropped"] for e in events),
        late_starts=sum(e["kind"] == "start" and e["dropped"] for e in events),
        peak_slip_ms=ms(max(slips)),
        end_packet_slip_ms=ms(record["slips_ns"][end_packet]),
        scheduled=len(jobs),
        periodic=sum(j["reason"] == "periodic" for j in jobs),
        periodic_started=sum(j["reason"] == "periodic" for j in ran),
        replaced=sum(j["status"] == "replaced" for j in jobs),
        started=len(ran),
        retries=sum(j["retry"] for j in ran),
        blank=sum(not j["text"] for j in ran),
        refreshable=sum(j["eligible_ticks"] > 0 for j in ran),
        refreshed=sum(bool(j["updates"]) for j in ran),
        updates=sum(len(j["updates"]) for j in jobs),
        total_advance_ms=sum(j["sample"] - j["original"] for j in ran) / 16,
        queued_ms=ms(sum(j["taken_ns"] - j["queued_ns"] for j in ran)),
        service_ms=ms(sum(j["finished_ns"] - j["taken_ns"] for j in ran)),
    )
    for label, key in (("identity", identity), ("words", words)):
        hit = next((e for e in drafts if key(e["text"]) == key(target)), None)
        at = hit["arrival_ns"] / 1e6 - end if hit else None
        exact = key(final) == key(target)
        refreshed = bool(
            hit
            and any(
                j["status"] == "published"
                and j["sample"] == hit["sample"]
                and j["text"] == hit["text"]
                and j["updates"]
                for j in ran
            )
        )
        row.update(
            {
                f"{label}_{k}": v
                for k, v in dict(
                    first_ms=round(at, 3) if hit else None,
                    sample_ms=round(hit["sample"] / 16 - end, 3) if hit else None,
                    first_age_ms=hit["age_ms"] if hit else None,
                    first_refreshed=refreshed,
                    matched=bool(hit),
                    before200=bool(hit and at < -200),
                    early=bool(hit and at < 0),
                    before120=bool(hit and at < 120),
                    final_exact=exact,
                    lost=bool(hit and not exact),
                ).items()
            }
        )
    return row


def sheet(path, rows):
    with path.open("x", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def paired(rows):
    """Each direction is a distinct pairing of the same source recordings."""
    index = {(r["pair"], r["turn"], r["arm"]): r for r in rows}
    if len(index) != len(rows):
        raise ValueError("Duplicate replay row")
    results = []
    for pair, turn in sorted({(r["pair"], r["turn"]) for r in rows}):
        if not all((pair, turn, a) in index for a in ARMS):
            raise ValueError("Missing comparison")
        a, b = (index[pair, turn, arm] for arm in ARMS)
        for label in ("identity", "words"):
            x, y = (r[label + "_first_ms"] for r in (a, b))
            both = x is not None and y is not None
            change = dict(
                pair=pair,
                turn=turn,
                target=label,
                original_ms=x,
                refresh_ms=y,
                gain_ms=round(x - y, 3) if both else None,
                both=both,
                earlier75=both and x - y >= 75,
                later75=both and y - x >= 75,
            )
            for metric in ("matched", "before200", "early", "before120", "final_exact", "lost"):
                old, new = (r[label + "_" + metric] for r in (a, b))
                change[metric + "_original"] = old
                change[metric + "_refresh"] = new
                change[metric + "_added"] = new and not old
                change[metric + "_removed"] = old and not new
            results.append(change)
    return results


def report(records, turns, dest):
    if len(records) != 4:
        raise ValueError("Incomplete comparison")
    totals, rows = [], []
    for i, (record, expected) in enumerate(zip(records, schedule(len(turns)), strict=True)):
        if (
            any(record[k] != v for k, v in expected.items())
            or [s["turn"] for s in record["spans"]] != expected["order"]
        ):
            raise ValueError("Incomplete or changed replay order")
        for k in ("versions", "vad", "vad_weights", "recognize"):
            if record["ready"][k] != records[0]["ready"][k]:
                raise ValueError("Runtime changed between blocks")
        validate(record)
        baseline = records[0 if i < 2 else 2]
        if signature(record) != signature(baseline):
            raise ValueError("Changed PCM, VAD or scheduler. Inspect observed.jsonl.")
        scored = [score(record, s, turns[s["turn"] - 1]) for s in record["spans"]]
        rows.extend(scored)
        stats = dict(
            block=record["block"],
            arm=record["arm"],
            pair=record["pair"],
            n=len(scored),
            start_load=record["load"],
            startup_ms=ms(record["ready"]["startup_ns"]),
            warm_ms=ms(record["ready"]["warm_ns"]),
            cpu_ms=ms(record["cpu_ns"]),
            wall_ms=ms(record["wall_ns"]),
            max_slip_ms=max(r["peak_slip_ms"] for r in scored),
        )
        for k in (
            "scheduled",
            "periodic",
            "periodic_started",
            "replaced",
            "started",
            "blank",
            "retries",
            "refreshable",
            "refreshed",
            "updates",
            "total_advance_ms",
            "queued_ms",
            "service_ms",
            "drops",
            "late_starts",
            "split",
            "no_start",
            "no_text",
            "no_final",
        ):
            stats[k] = round(sum(r[k] for r in scored), 3)
        for label in ("identity", "words"):
            first = [r[label + "_first_ms"] for r in scored if r[label + "_matched"]]
            stats[label + "_median_if_hit_ms"] = statistics.median(first) if first else None
            for k in (
                "matched",
                "first_refreshed",
                "before200",
                "early",
                "before120",
                "final_exact",
                "lost",
            ):
                key = label + "_" + k
                stats[key] = sum(r[key] for r in scored)
        totals.append(stats)
    comparisons = paired(rows)
    summary = []
    for label in ("identity", "words"):
        group = [r for r in comparisons if r["target"] == label]
        summary.append(
            dict(
                target=label,
                paired_observations=len(group),
                recordings=len({r["turn"] for r in group}),
                **{k: sum(r[k] for r in group) for k, v in group[0].items() if isinstance(v, bool)},
            )
        )
    sheet(dest / "turns.csv", rows)
    sheet(dest / "summary.csv", totals)
    sheet(dest / "paired.csv", comparisons)
    sheet(dest / "comparison.csv", summary)
    return summary


def model_hashes():
    # Read the repository's pinned public checksums only. Never load its downloader.
    src = ast.parse(Path("scripts/alternate_asr.py").read_text())
    assignment = next(
        n
        for n in src.body
        if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "VERSIONS" for t in n.targets)
    )
    expected = ast.literal_eval(assignment.value)["v2"][1]
    actual = {p: sha(Path(".local/models/parakeet-v2") / p) for p in expected}
    if actual != expected:
        raise ValueError("Unverified local v2 model")
    return actual


async def run(manifest, dest, threads):
    if not dest.resolve().is_relative_to(Path(".local/work").resolve()):
        raise ValueError("Use a new private directory under .local/work")
    if sha(RECOGNIZE) != PIN:
        raise ValueError("Changed recognizer source. Review probe first.")
    source = (
        Path("bench/preview_refresh.py"),
        RECOGNIZE,
        Path("workers/check_speech.py"),
        Path("workers/assisted.py"),
        Path("workers/turn_policy.py"),
        Path("scripts/alternate_asr.py"),
    )
    if manifest not in INPUTS or manifest.is_symlink():
        raise ValueError("Use a development manifest")
    hashes = {str(p): sha(p) for p in (*source, manifest)}
    clips, files = load_pcm(manifest)
    hashes.update({str(p): sha(p) for p in files})
    blocks = schedule(len(clips))
    plan = dict(
        description=__doc__,
        manifest=str(manifest),
        blocks=blocks,
        inputs=hashes,
        child_env=child_env(),
        commands=[command(a, threads) for a in ARMS],
        model="v2-retry",
        threads=threads,
        model_sha256=model_hashes(),
        rate=RATE,
        lead_samples=LEAD,
        tail_samples=TAIL,
        packet_samples=PACKET,
        pcm_sha256=[digest(c) for c in clips],
        python=sys.version,
    )
    dest.mkdir(parents=True, exist_ok=False)
    (dest / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    records = []
    with (dest / "observed.jsonl").open("x") as out, (dest / "worker.log").open("x") as log:
        for spec in blocks:
            pcm, spans = payload(clips, spec["order"])
            load = os.getloadavg()[0]
            actual = await collect(pcm, spec["arm"], threads, log)
            record = dict(**spec, load=load, spans=spans, **actual)
            print(json.dumps(record, separators=(",", ":")), file=out, flush=True)
            records.append(record)
            print(
                spec["block"],
                spec["arm"],
                len(record["jobs"]),
                "scheduled",
                sum(bool(j["updates"]) for j in record["jobs"]),
                "updated",
                flush=True,
            )
    if any(sha(Path(p)) != h for p, h in hashes.items()) or model_hashes() != plan["model_sha256"]:
        raise ValueError("Source, input or weights changed during replay")
    # Reference text and timing are available to the scorer only.
    print(json.dumps(report(records, json.loads(manifest.read_text())["turns"], dest), indent=2))


if __name__ == "__main__":
    os.umask(0o077)
    if len(sys.argv) == 4 and sys.argv[1] == "--worker":
        worker(sys.argv[2], int(sys.argv[3]))
    else:
        cli = argparse.ArgumentParser(description=__doc__)
        cli.add_argument("manifest", type=Path, choices=INPUTS)
        cli.add_argument("dest", type=Path)
        cli.add_argument("--threads", type=int, choices=(1, 3), default=1)
        asyncio.run(run(**vars(cli.parse_args())))
