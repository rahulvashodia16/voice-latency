"""Offline DEVELOPMENT screen of private v2-retry decoder right context.

Replay every captured scheduler call, even simultaneous or superseded ones.
No pacing, queue, stale-result filter, primary recognizer or speech decision.
"plus" adds only the measured independent cost of the first matching snapshot
(including a blank retry) to its real sample clock. It is not live latency.
Final means last nonempty private draft of the last VAD segment, or blank.
"""

import argparse
import csv
import hashlib
import json
import os
import random
import statistics
import struct
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import numpy as np

PADS = (0, 64, 128, 256, 384)
CUTOFFS = (-300, -200, -100, 0, 100, 200)
RATE, LEAD, TAIL = 16000, 6400, 16000
SEED = 703271
PUBLIC, REQUESTS = (Path(f"bench/callers/{s}/input.json") for s in ("public", "requests"))
LOGS = tuple(Path(f"runs/screen/rec-decode-{i}.jsonl") for i in ("01", "02"))
SOURCES = tuple(
    Path(p)
    for p in (
        "bench/preview_padding.py",
        "bench/transcription.py",
        "workers/recognize.py",
        "workers/check_speech.py",
        "workers/turn_policy.py",
    )
)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def frame(pcm):
    """Only packet lengths cross the pipe with PCM. A short read ends a recording."""
    return b"".join(
        struct.pack("<H", len(block)) + block
        for i in range(0, len(pcm) + 1, 1024)
        for block in [pcm[i : i + 1024]]
    )


class PCM:
    def __init__(self, pipe):
        self.pipe = pipe
        self.sample = 0
        self.digest = hashlib.sha256()

    def read(self, size):
        (n,) = struct.unpack("<H", self.pipe.read(2))
        if n > size or n % 2:
            raise ValueError("Invalid PCM frame")
        block = self.pipe.read(n)
        if len(block) != n:
            raise EOFError("Truncated PCM")
        self.sample += n // 2
        self.digest.update(block)
        return block


def decode(model, audio, pad):
    from workers.recognize import dither_copy

    def once(blocks):
        stream = model.create_stream()
        stream.accept_waveform(RATE, np.pad(np.concatenate(blocks), (0, pad * 16)))
        model.decode_stream(stream)
        return stream.result.text.strip()

    start = time.perf_counter_ns()
    text = once(audio)
    first = time.perf_counter_ns() - start
    retry = not text
    if retry:
        text = once(dither_copy(audio))
    elapsed = time.perf_counter_ns() - start if retry else first
    return dict(pad_ms=pad, text=text, retry=retry, first_ns=first, elapsed_ns=elapsed)


def capture(raw, model, vad, rng):
    """As in private_preview, return no proposal to the real scheduler."""
    from workers.recognize import recognize

    starts, ends, windows = [], [], []

    def schedule(_, audio):
        snapshot = tuple(audio)
        original = np.concatenate(snapshot)
        windows.append(
            dict(
                segment=len(starts),
                sample=raw.sample,
                samples=len(original),
                float32_sha256=hashlib.sha256(original).hexdigest(),
                results=[decode(model, snapshot, p) for p in rng.sample(PADS, len(PADS))],
            )
        )
        return ""

    for event, _ in recognize(raw, model, vad, None, decoder=schedule, preview=True):
        if event == "start":
            starts.append(raw.sample)
        elif event == "end":
            ends.append(raw.sample)
    return dict(
        starts=starts,
        ends=ends,
        windows=windows,
        received=raw.sample,
        stream_sha256=raw.digest.hexdigest(),
    )


def worker():
    from importlib.metadata import version

    from pipecat.audio.vad import silero

    from workers.check_speech import decoder

    model = decoder("v2", threads=1)
    rng = random.Random(SEED)
    source = Path(silero.__file__)
    print(
        json.dumps(
            dict(
                versions={k: version(k) for k in ("pipecat-ai", "sherpa-onnx", "onnxruntime", "numpy")},
                vad_sha256=sha(source),
                silero_sha256=sha(source.parent / "data/silero_vad.onnx"),
            )
        ),
        flush=True,
    )
    while sys.stdin.buffer.peek(1):
        vad = silero.SileroVADAnalyzer()
        vad.set_sample_rate(RATE)
        record = capture(PCM(sys.stdin.buffer), model, vad, rng)
        print(json.dumps(record), flush=True)


def regional(rows, audio):
    """The public comparison requires the exact source and one real recorded final."""
    found = {}
    for row in rows:
        if row["system"] != "regional-en":
            continue
        i = row["index"]
        if i in found or not 1 <= i <= len(audio):
            raise ValueError("Duplicate or unexpected regional-en row")
        item = audio[i - 1]
        if (item["file"], item["sha256"]) != (row["source"], row["sha256"]):
            raise ValueError("Unmatched recording")
        finals = [e["text"] for e in row["events"] if e["event"] == "EndOfTurn" and e["text"]]
        if finals != [row["transcript"]]:
            raise ValueError("Expected one matching regional-en final")
        found[i] = row["transcript"]
    if len(found) != len(audio):
        raise ValueError("Missing regional-en comparison")
    return [found[i] for i in range(1, len(audio) + 1)]


def score(record, reference, end_ms, historical=None):
    from bench.transcription import edits, words
    from workers.turn_policy import identity

    expected = words(reference)
    targets = [("words", words, expected)]
    if historical is not None:
        targets.extend([("identity", identity, identity(historical)), ("verbatim", str, historical)])
    if not all(target for _, _, target in targets):
        raise ValueError("Empty comparison target")
    rows = []
    segments = len(record["starts"])
    series = {pad: [] for pad in PADS}
    for win in record["windows"]:
        if sorted(r["pad_ms"] for r in win["results"]) != list(PADS):
            raise ValueError("Unpaired window")
        for r in win["results"]:
            series[r["pad_ms"]].append(dict(r, sample=win["sample"], segment=win["segment"]))
    for pad, events in series.items():
        drafts = [e for e in events if e["text"]]
        final = next((e["text"] for e in reversed(drafts) if e["segment"] == segments), "")
        for label, key, target in targets:
            first = next((e for e in drafts if key(e["text"]) == target), None)
            delta = (first["sample"] - LEAD) / 16 - end_ms if first else None
            cost = first["elapsed_ns"] / 1e6 if first else None
            rows.append(
                dict(
                    pad_ms=pad,
                    target=label,
                    segments=segments,
                    split=segments > 1,
                    windows=len(events),
                    no_text=not drafts,
                    final=final,
                    final_exact=key(final) == target,
                    words=len(expected),
                    final_word_errors=edits(expected, words(final)),
                    first_segment=first["segment"] if first else None,
                    first_sample_ms=delta,
                    first_cost_ms=cost,
                    first_plus_ms=delta + cost if first else None,
                    retries=sum(e["retry"] for e in events),
                    recovered=sum(e["retry"] for e in drafts),
                    total_cost_ms=sum(e["elapsed_ns"] for e in events) / 1e6,
                )
            )
    return rows


def summarize(records):
    groups = {}
    for i, rows in enumerate(records):
        for r in rows:
            groups.setdefault((r["target"], r["pad_ms"]), {})[i] = r
    totals, paired = [], []
    for (target, pad), group in groups.items():
        base = groups[target, 128]
        if group.keys() != base.keys():
            raise ValueError("Unpaired recordings")
        rows = list(group.values())
        hits = [r for r in rows if r["first_sample_ms"] is not None]
        totals.append(
            dict(
                target=target,
                pad_ms=pad,
                n=len(rows),
                ever=len(hits),
                missed=len(rows) - len(hits),
                no_start=sum(not r["segments"] for r in rows),
                no_windows=sum(not r["windows"] for r in rows),
                no_final=sum(not r["final"] for r in rows),
                lost_after_hit=sum(not r["final_exact"] for r in hits),
                **{
                    k: sum(r[k] for r in rows)
                    for k in (
                        "split",
                        "no_text",
                        "windows",
                        "retries",
                        "recovered",
                        "final_exact",
                        "words",
                        "final_word_errors",
                        "total_cost_ms",
                    )
                },
                **{
                    f"median_{c}_if_hit_ms": statistics.median(r[f"first_{c}_ms"] for r in hits)
                    if hits
                    else None
                    for c in ("sample", "cost", "plus")
                },
            )
        )
        for clock in ("sample", "plus"):
            field = f"first_{clock}_ms"
            for cutoff in CUTOFFS:
                a, b = (
                    {i for i, r in g.items() if r[field] is not None and r[field] <= cutoff}
                    for g in (group, base)
                )
                paired.append(
                    dict(
                        target=target,
                        pad_ms=pad,
                        n=len(rows),
                        clock=clock,
                        cutoff_ms=cutoff,
                        hits=len(a),
                        hits_128=len(b),
                        gained=len(a - b),
                        lost=len(b - a),
                        both=len(a & b),
                        neither=len(rows) - len(a | b),
                    )
                )
    return totals, paired


def load_audio(manifest):
    """Read whole files at the benchmark's linear PCM precision; no marks or trims."""
    import soundfile as sf
    from scipy.signal import resample_poly

    audio, streams = [], []
    for item in json.loads(manifest.read_text())["turns"]:
        name = item["file"]
        path = manifest.parent / name
        if name != path.name or path.is_symlink() or path.suffix not in (".wav", ".flac"):
            raise ValueError("Expected a local recording beside the manifest")
        digest = sha(path)
        x, rate = sf.read(path, dtype="float32")
        if x.ndim != 1 or not 0 < len(x) <= 30 * rate or not np.isfinite(x).all():
            raise ValueError("Expected a short, finite mono recording")
        if rate != RATE:
            x = resample_poly(x, RATE, rate)
        pcm = np.clip(np.rint(x * 32768), -32768, 32767).astype("<i2").tobytes()
        streams.append(bytes(LEAD * 2) + pcm + bytes(TAIL * 2))
        audio.append(
            dict(
                file=name,
                sha256=digest,
                original_rate=rate,
                samples=len(x),
                pcm_sha256=hashlib.sha256(pcm).hexdigest(),
                stream_sha256=hashlib.sha256(streams[-1]).hexdigest(),
            )
        )
    return audio, streams


def collect(dest, audio, streams):
    env = {
        k: "1"
        for k in (
            "OPENBLAS_NUM_THREADS",
            "OMP_NUM_THREADS",
            "MKL_NUM_THREADS",
            "VECLIB_MAXIMUM_THREADS",
            "NUMEXPR_NUM_THREADS",
            "BLIS_NUM_THREADS",
        )
    }
    env.update(PATH=os.defpath, PYTHONNOUSERSITE="1")
    command = ["workers/pipecat/.venv/bin/python", "-B", "-m", "bench.preview_padding", "--worker"]
    start = time.perf_counter()
    with (dest / "worker.log").open("x") as log, (dest / "observed.jsonl").open("x") as out:
        with subprocess.Popen(
            command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log
        ) as p:
            try:
                ready = json.loads(p.stdout.readline())
                ready.update(startup_s=time.perf_counter() - start, command=command, environment=env)
                (dest / "worker.json").write_text(json.dumps(ready, indent=2) + "\n")
                for i, (item, stream) in enumerate(zip(audio, streams, strict=True), 1):
                    p.stdin.write(frame(stream))
                    p.stdin.flush()
                    record = json.loads(p.stdout.readline())
                    if record["stream_sha256"] != item["stream_sha256"] or record["received"] * 2 != len(
                        stream
                    ):
                        raise ValueError("Received samples differ from input")
                    record.update(index=i, **item)
                    print(json.dumps(record), file=out, flush=True)
                    print(
                        f"{i}/{len(audio)}  {len(record['windows'])} windows  {time.perf_counter() - start:.1f}s",
                        flush=True,
                    )
                p.stdin.close()
                if p.wait() != 0:
                    raise RuntimeError("Decoder exit failure, see worker.log")
            finally:
                if p.poll() is None:
                    p.kill()


def sheet(path, rows):
    with path.open("x", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def run(manifest, dest):
    if manifest not in (PUBLIC, REQUESTS) or manifest.is_symlink():
        raise ValueError("Use only the two development manifests")
    if not dest.resolve().is_relative_to(Path(".local/work/hr-padding").resolve()):
        raise ValueError("Choose a private result directory under .local/work/hr-padding")
    logs = LOGS if manifest == PUBLIC else ()
    files = (*SOURCES, manifest, *logs)
    hashes = {str(path): sha(path) for path in files}
    audio, streams = load_audio(manifest)
    model = Path(".local/models/parakeet-v2")
    model_hashes = {
        p: sha(model / p)
        for p in (
            "tokens.txt",
            "encoder.int8.onnx",
            "decoder.int8.onnx",
            "joiner.int8.onnx",
        )
    }
    dest.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(dest / "source.zip", "x") as bundle:
        for source in SOURCES:
            bundle.write(source)
    plan = dict(
        description=__doc__,
        manifest=str(manifest),
        inputs=hashes,
        audio=audio,
        source_zip=sha(dest / "source.zip"),
        rate=RATE,
        lead_samples=LEAD,
        tail_samples=TAIL,
        padding_ms=PADS,
        seed=SEED,
        cutoffs_ms=CUTOFFS,
        model="v2-retry",
        threads=1,
        model_sha256=model_hashes,
    )
    (dest / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    collect(dest, audio, streams)
    if (
        any(sha(path) != hashes[str(path)] for path in files)
        or any(sha(manifest.parent / a["file"]) != a["sha256"] for a in audio)
        or any(sha(model / p) != h for p, h in model_hashes.items())
    ):
        raise ValueError("Sources or recordings changed during collection")

    # Only now read targets and timing marks. They never enter the worker.
    historical = (
        regional((json.loads(line) for p in logs for line in p.read_text().splitlines()), audio)
        if logs
        else [None] * len(audio)
    )
    turns = json.loads(manifest.read_text())["turns"]
    records = [json.loads(line) for line in (dest / "observed.jsonl").read_text().splitlines()]
    groups = []
    for item, turn, record, target in zip(audio, turns, records, historical, strict=True):
        if record["sha256"] != item["sha256"] or not 0 < turn["end_ms"] <= item["samples"] / 16:
            raise ValueError("Incorrect pairing or end mark")
        rows = score(record, turn["text"], turn["end_ms"], target)
        for r in rows:
            r.update(
                index=record["index"],
                source=turn["file"],
                end_ms=turn["end_ms"],
                reference=turn["text"],
                regional_en=target,
            )
        groups.append(rows)
    totals, paired = summarize(groups)
    sheet(dest / "turns.csv", [r for group in groups for r in group])
    sheet(dest / "paired.csv", paired)
    sheet(dest / "summary.csv", totals)


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] == ["--worker"]:
        worker()
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("manifest", type=Path, choices=(PUBLIC, REQUESTS))
        parser.add_argument("dest", type=Path)
        run(**vars(parser.parse_args()))
