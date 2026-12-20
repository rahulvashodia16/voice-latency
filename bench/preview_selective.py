"""Paired, paced development test of a syntax-sensitive private ASR reset.

Run from the repo root with .venv/bin/python -B -m bench.preview_selective
.local/work/selective-01. No answers, network access or playout authority.
"""

import argparse
import ast
import asyncio
import importlib.util
import json
import os
import resource
import sys
import threading
import time
from bisect import bisect_right
from dataclasses import asdict, dataclass
from functools import partial
from importlib.metadata import version
from pathlib import Path

from bench import preview_boundary as baseline
from bench.preview_refresh import FRAME, PIN, RATE, RECOGNIZE, digest, once, sha
from workers.grammar import BINARY, DirectRequest, looks_direct
from workers.turn_policy import _QUESTION, completion, tokens

BASE, EXTEND, SELECTIVE = 176, 560, "selective"
ARMS = (BASE, SELECTIVE)
MAX_AGE = 450
BINARY_HASH = "195f374d7a80ef80a26c26916b7bfb0d6af1c9aa59437b1e0d8b9bce43ab25bb"
PINS = {
    "bench/preview_boundary.py": "0bf28033b34c9ad33475caaf75dd3a39bc75e50db8749112cfea2ad1e87f12cd",
    "bench/preview_refresh.py": "3887d1191cf946c3f25f8a89c76771ef8f95098a6f729489aae8aa7cdf219ff9",
    "workers/grammar.py": "3d8981b89ef73316f9411a67838f8883e5c5bd8d195da7920e39b0a2bba04c22",
    "workers/turn_policy.py": "3aa89016588608774d0824a95b233ed25cb30ef15aa584d5d56dc9045d7b07f9",
    "workers/turn_tags.swift": "4076dcca5bcdeac0b1078ddb5d55f0d38cebd196b18e9d0c5d6008d811706020",
    str(RECOGNIZE): PIN,
}
EXTRA = (
    Path("bench/preview_selective.py"),
    Path("workers/grammar.py"),
    Path("workers/turn_tags.swift"),
    Path("results/engineering/preview/selective/PROTOCOL.md"),
)


def eligible(text):
    """Require a single declarative or unfinished clause, never a clear question."""
    if len(text) > 800 or sum(bool(w) for w in tokens(text)) < 4 or any(c in text for c in "?!\n\r"):
        return False
    if ". " in text or _QUESTION.match(text):
        return False
    state = completion(text)
    return state == "fragment" or (state != "direct" and text.endswith("."))


def subject_verb(tags):
    """Positive syntax evidence only. Imperative or unknown starts do not suffice."""
    if not tags or looks_direct(tags) or "Unknown" in tags:
        return False
    if tags[0] in ("Noun", "Pronoun"):
        return tags[1:2] == ["Verb"] or tags[1:3] == ["Adverb", "Verb"]
    return tags[0] in ("Determiner", "Adjective") and tags[1:3] == ["Noun", "Verb"]


@dataclass
class Snapshot:
    segment: int
    sample: int
    tail: bool
    ready_ns: int | None = None
    text: str = ""
    tags: list | None = None


def decision(row, reads):
    job = row["job"]
    if row["used"]:
        return "already_extended"
    if not job or job["segment"] != row["segment"] or not job["tail"]:
        return "no_tail"
    if job["ready_ns"] is None or job["ready_ns"] > row["decided_ns"]:
        return "pending"
    age = row["sample"] - job["sample"]
    elapsed = row["decided_ns"] - baseline.stamp(reads, job["sample"], FRAME)
    if not 0 <= age <= min(row["quiet_ms"], MAX_AGE) * 16 or not 0 <= elapsed <= MAX_AGE * 1_000_000:
        return "stale"
    if not eligible(job["text"]):
        return "no_clause"
    return "extend" if subject_verb(job["tags"]) else "no_syntax"


class Gate:
    """One pause extension per native segment. Only the decoder thread calls the tagger."""

    def __init__(self, tag, reads, clock=time.monotonic_ns):
        self.tag, self.reads, self.clock = tag, reads, clock
        self.lock = threading.Lock()
        self.segment, self.used = 0, False
        self.latest = self.hold = None
        self.rows = []

    def start(self, segment):
        if self.hold is not None or segment != self.segment + 1:
            raise ValueError("Unexpected segment transition")
        with self.lock:
            self.latest = None
            self.segment, self.used = segment, False

    def offer(self, segment, sample, tail):
        with self.lock:
            if segment != self.segment:
                raise ValueError("Unexpected job segment")
            self.latest = Snapshot(segment, sample, bool(tail))
            return self.latest

    def finish(self, job, text):
        if not job.tail:
            return
        with self.lock:
            if job is not self.latest or self.used:
                return
        # Publish ASR to the ordinary output before tagging. No reader or queue
        # lock is held during synchronous IPC. The tagger returns [] on timeout.
        tags = self.tag(text) if eligible(text) else []
        with self.lock:
            if job is self.latest and not self.used:
                job.text, job.tags = text, tags
                job.ready_ns = self.clock()

    def wait(self, sample, quiet, tentative):
        """Called once per active frame, directly before the ordinary end test."""
        if self.hold is not None:
            if quiet < BASE or tentative:
                self.hold.update(outcome="resumed", stop=sample, stop_quiet=quiet)
                self.hold = None
                return BASE
            if quiet >= EXTEND:
                self.hold.update(outcome="expired", stop=sample, stop_quiet=quiet)
                self.hold = None
            return EXTEND
        if tentative or quiet < BASE:
            return BASE
        with self.lock:
            row = dict(
                segment=self.segment,
                sample=sample,
                quiet_ms=quiet,
                decided_ns=self.clock(),
                job=asdict(self.latest) if self.latest else None,
                used=self.used,
            )
        row["reason"] = decision(row, self.reads)
        self.rows.append(row)
        if row["reason"] == "extend":
            self.hold, self.used = row, True
            return EXTEND
        row.update(outcome="reset", stop=sample, stop_quiet=quiet)
        return BASE


def instrument(source, namespace, gate, meter):
    """Compile only the two pinned functions into an isolated namespace."""
    if digest(source) != PIN:
        raise ValueError("Changed recognizer source")
    text = source.decode()
    methods = {
        n.name: ast.get_source_segment(text, n)
        for n in ast.parse(text).body
        if isinstance(n, ast.FunctionDef) and n.name in ("recognize", "private_preview")
    }
    reader, queue = methods["recognize"], methods["private_preview"]
    # Only a real quiet snapshot or its later confirmation covers the tail.
    reader = once(reader, "def snapshot():", "def snapshot(tail=False):")
    reader = once(reader, "reading = decode(recognizer, audio)", "reading = decode(recognizer, audio, tail)")
    for target, flag in (("proposal", "not tentative"), ("current", "True")):
        reader = once(
            reader,
            f"{target} = with_prefix(snapshot())",
            f"{target} = with_prefix(snapshot({flag}))",
        )
    reader = once(
        reader,
        "if preview:\n            delay = question_ms",
        "if preview:\n            delay = _gate.wait(raw.received // 2, quiet, tentative)",
    )
    queue = once(queue, "def schedule(_, audio):", "def schedule(_, audio, tail=False):")
    queue = once(
        queue,
        "pending = (segment,tuple(audio),capture.received // 2)",
        "sample = capture.received // 2\n            pending = (segment,tuple(audio),sample,_gate.offer(segment,sample,tail))",
    )
    queue = once(queue, "turn, audio, sample = pending", "turn, audio, sample, job = pending")
    queue = once(queue, "segment+=1", "segment+=1\n                    _gate.start(segment)")
    queue = once(
        queue, "prior=(turn,text)", "prior=(turn,text)\n                _gate.finish(job, text)"
    )
    scope = dict(namespace, _gate=gate)
    exec(compile(reader + "\n\n" + queue, "<selective-preview>", "exec"), scope)
    scope["recognize"] = partial(meter.observe, scope["recognize"], BASE)
    return scope["private_preview"]


def verify_pins():
    for name, h in PINS.items():
        path = Path(name)
        if path.is_symlink() or sha(path) != h:
            raise ValueError(f"Review modified dependency {name}")
    if BINARY.is_symlink() or sha(BINARY) != BINARY_HASH:
        raise ValueError("Unexpected grammar executable")


def worker(arm):
    verify_pins()
    if arm == BASE:
        return baseline.worker(BASE)
    if arm != SELECTIVE:
        raise ValueError("Unknown mode")
    from pipecat.audio.vad import silero

    from workers import recognize
    from workers.check_speech import decoder

    model = decoder("v2", threads=3)
    vad = silero.SileroVADAnalyzer()
    vad.set_sample_rate(RATE)
    meter = baseline.Meter(sys.stdin.buffer)
    path = Path(silero.__file__)
    with DirectRequest() as parser:
        gate = Gate(parser.tag, meter.read_ns)
        process = instrument(RECOGNIZE.read_bytes(), vars(recognize), gate, meter)
        ready = dict(
            arm=arm,
            recognize=PIN,
            python=sys.version,
            vad=sha(path),
            vad_weights=sha(path.parent / "data/silero_vad.onnx"),
            versions={k: version(k) for k in ("pipecat-ai", "sherpa-onnx", "onnxruntime", "numpy")},
        )
        print(json.dumps(ready), flush=True)
        before = time.process_time_ns()
        process(meter, model, vad, sys.stdout, timed=True, retry_empty=True)
        elapsed = time.process_time_ns() - before
        if any("decode_latest" in t.name for t in threading.enumerate()):
            raise TimeoutError("Native decoder did not drain")
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    print(
        json.dumps(
            dict(
                cpu_ns=elapsed,
                total_cpu_ns=time.process_time_ns(),
                read_ns=meter.read_ns,
                segments=meter.segments,
                stream_sha256=meter.hash.hexdigest(),
                decisions=gate.rows,
                child_processes_cpu_ms=round(1000 * (usage.ru_utime + usage.ru_stime), 3),
            )
        ),
        flush=True,
    )


def validate_decisions(record):
    """Check each snapshot against its segment, microphone trace and native reset."""
    reads = [t + record["origin_ns"] for t in record["read_ns"]]
    rows = iter(record["decisions"])
    segments = record["segments"]
    partials = {(e["sample"], e["text"]) for e in record["events"] if e["kind"] == "partial"}
    for segment, (a, z) in enumerate(zip(segments[::2], segments[1::2], strict=True), 1):
        start, end = a[1], z[1]
        last = start
        for used in (False, True):
            r = next(rows, None)
            if not r or r["segment"] != segment or r["used"] is not used:
                raise ValueError("Missing or displaced pause decision")
            s, q, t, stop, quiet = (
                r[k] for k in ("sample", "quiet_ms", "decided_ns", "stop", "stop_quiet")
            )
            if (
                not last < s <= stop <= end
                or s % FRAME
                or stop % FRAME
                or not BASE <= q < BASE + 32
                or q % 8
                or t < baseline.stamp(reads, s, FRAME)
                or (s < len(reads) * FRAME and t > reads[s // FRAME])
            ):
                raise ValueError("Decision outside ordinary pause")
            job = r["job"]
            if job:
                sample, ready = job["sample"], job["ready_ns"]
                if job["segment"] != segment or not start <= sample <= s or sample % FRAME:
                    raise ValueError("Stale segment or future audio")
                if ready is None:
                    if job["text"] or job["tags"] is not None:
                        raise ValueError("Unfinished job supplied evidence")
                elif (
                    not job["tail"]
                    or not baseline.stamp(reads, sample, FRAME) <= ready <= t
                    or (
                        job["text"]
                        and not any(start <= i <= sample and word == job["text"] for i, word in partials)
                    )
                ):
                    raise ValueError("Unverified reading")
            if r["reason"] != decision(r, reads):
                raise ValueError("Decision disagrees with supplied evidence")
            if r["reason"] == "extend":
                expected = q + (stop - s) // 16
                if used or stop == s or expected >= EXTEND + 32:
                    raise ValueError("Unbounded hold")
                if r["outcome"] == "resumed" and 0 <= quiet < BASE and not quiet % 8:
                    last = stop
                    continue
                if r["outcome"] != "expired" or not EXTEND <= quiet == expected:
                    raise ValueError("Wrong extended reset")
            elif r["outcome"] != "reset" or (s, q) != (stop, quiet):
                raise ValueError("Delay without supporting syntax")
            if (stop, quiet) != (end, z[2]):
                raise ValueError("Different native endpoint")
            break
    if next(rows, None) is not None:
        raise ValueError("Extra decisions")


def validate(record, expected_hash, samples):
    if record["arm"] not in ARMS:
        raise ValueError("Unknown arm")
    # Both settings use the same minimum. Longer decisions need a second proof.
    baseline.validate(dict(record, arm=BASE), expected_hash, samples)
    if record["arm"] == SELECTIVE:
        validate_decisions(record)
    elif "decisions" in record:
        raise ValueError("Control modified")


def command(arm):
    cmd = baseline.command(arm)
    if arm not in ARMS or cmd[3] != "bench.preview_boundary":
        raise ValueError("Unexpected child command")
    cmd[3] = "bench.preview_selective"
    return cmd


def decision_rows(records):
    for block in records:
        for row in block.get("decisions", []):
            (span,) = [s for s in block["spans"] if s["start"] < row["sample"] <= s["stop"]]
            job = row["job"]
            ready = job and job["ready_ns"]
            # Sender age is an audit only. It never reaches the child.
            offset = row["decided_ns"] - block["origin_ns"]
            sent = bisect_right(block["sent_ns"], offset) * baseline.PACKET
            yield dict(
                block=block["block"],
                source=block["source"],
                direction=block["direction"],
                case=span["case"],
                gap=span["gap"],
                segment=row["segment"],
                sample=row["sample"],
                quiet_ms=row["quiet_ms"],
                snapshot=job and job["sample"],
                sender_age_ms=(sent - job["sample"]) / 16 if job else None,
                tail=job and job["tail"],
                ready_margin_ms=baseline.ms(row["decided_ns"] - ready) if ready is not None else None,
                reason=row["reason"],
                outcome=row["outcome"],
                stop=row["stop"],
                stop_quiet=row["stop_quiet"],
            )


def driver():
    """Apply arm labels in a private copy. Reuse the pinned scheduler and scoring."""
    verify_pins()
    spec = importlib.util.spec_from_file_location(
        "_private_boundary_replay", Path("bench/preview_boundary.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.METHODS = (*module.METHODS, *EXTRA)
    module.ARMS = ARMS
    module.command = command
    module.validate = validate
    original_summary, original_report = module.summarize, module.report

    def summarize(pairs):
        summary = original_summary(pairs)
        for r in summary:
            r["n_selective"] = r.pop("n560")
        return summary

    def report(records, blocks, labels, dest):
        original_report(records, blocks, labels, dest)
        verify_pins()
        choices = list(decision_rows(records))
        if choices:
            baseline.sheet(dest / "decisions.csv", choices)
        else:
            # Preserve empty outputs and their ordinary misses.
            with (dest / "decisions.csv").open("x") as f:
                f.write(
                    "block,source,direction,case,gap,segment,sample,quiet_ms,snapshot,sender_age_ms,tail,ready_margin_ms,reason,outcome,stop,stop_quiet\n"
                )

    module.summarize = summarize
    module.report = report
    module.diagnostics = lambda r: dict(
        baseline.diagnostics(r),
        child_processes_cpu_ms=r.get("child_processes_cpu_ms"),
        decisions=len(r.get("decisions", [])),
    )
    return module


if __name__ == "__main__":
    os.umask(0o077)
    sys.addaudithook(baseline.forbid_network)
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        worker(BASE if sys.argv[2] == str(BASE) else sys.argv[2])
    else:
        cli = argparse.ArgumentParser(description=__doc__)
        cli.add_argument("dest", type=Path)
        asyncio.run(driver().run(cli.parse_args().dest))
