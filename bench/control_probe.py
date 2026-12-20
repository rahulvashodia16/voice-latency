"""Offline observation of the real optional playback pause detector.

Run with the worker's ONNX runtime. Each item starts from synthetic quiet.
Reference labels never enter the detector. The model reads only received
PCM up to the short pause. Processing time and sample age stay separate.
"""

import argparse
import asyncio
import csv
import hashlib
import json
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from workers.spoken_controls import ASSETS, KEYWORDS, Controls, spotter
from workers.turn_policy import Floor


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Trace:
    def __init__(self):
        self.rows = []

    def log(self, event, **fields):
        if event != "control_checked":
            raise ValueError("Detector failed")
        self.rows.append(fields)


async def check(model, pcm):
    if not pcm or len(pcm) % 2:
        raise ValueError("Expected signed PCM16")
    samples = bytes(16000) + pcm + bytes(32000)
    floor, gate, trace = Floor(), Controls(model), Trace()
    cost = 0.0
    try:
        for a in range(0, len(samples) - 639, 640):
            block = samples[a : a + 640]
            for i in (0, 320):
                floor.push(memoryview(block[i : i + 320]).cast("h"), active=False)
            stamp = time.perf_counter()
            gate.feed(block, floor, True, "audible", trace)
            if gate.task is not None:
                # Wait here only in the offline diagnostic. Live checks are
                # asynchronous and a late result can be forfeited.
                await gate.task
                cost += 1000 * (time.perf_counter() - stamp)
            if gate.detected:
                break
        return dict(
            evaluations=len(trace.rows),
            detected=gate.detected,
            sample_age_ms=trace.rows[-1]["elapsed_ms"] if trace.rows else None,
            decoder_ms=round(cost, 3),
        )
    finally:
        await gate.close()


def inputs(folder, kind):
    if kind == "commands":
        with (folder / "index.jsonl").open() as f:
            for line in f:
                row = json.loads(line)
                path = (folder / row["path"]).resolve()
                if folder.resolve() not in path.parents or digest(path) != row["wav_sha256"]:
                    raise ValueError("Source changed")
                yield row["id"], path
    elif kind == "conversation":
        scenario = json.loads((folder / "input.json").read_text())
        for i, turn in enumerate(scenario["turns"], 1):
            yield str(i), folder / turn["file"]
    elif kind == "short":
        for i in sorted(d for d in folder.iterdir() if d.is_dir() and d.name.isdigit()):
            for item in ("ack", "command"):
                yield i.name + "-" + item, i / item / "02.flac"
    else:
        with (folder / (kind + "_results.csv")).open() as f:
            for row in csv.DictReader(f):
                if row["condition"] == "clean":
                    yield row["file"], folder / row["file"]


def encode(x, band):
    if band == "PCMU":
        import audioop

        from scipy.signal import resample_poly

        q = resample_poly(x.astype(np.float32) / 32768, 1, 2)
        w = audioop.lin2ulaw(np.clip(np.rint(q * 32768), -32768, 32767).astype("<i2").tobytes(), 2)
        v = np.frombuffer(audioop.ulaw2lin(w, 2), "<i2").astype(np.float32) / 32768
        return np.clip(np.rint(resample_poly(v, 2, 1) * 32768), -32768, 32767).astype("<i2").tobytes()
    if band != "linear":
        raise ValueError("Unknown codec")
    return x.astype("<i2").tobytes()


async def run(args):
    model = spotter()
    items = list(inputs(args.source, args.kind))
    if not items or len({key for key, _ in items}) != len(items):
        raise ValueError("No inputs or duplicate IDs")
    paths = [
        KEYWORDS,
        KEYWORDS.with_name("spoken_controls.py"),
        KEYWORDS.with_name("turn_policy.py"),
        Path(__file__),
        *sorted(ASSETS.glob("*")),
    ]
    plan = dict(
        hashes={p.name: digest(p) for p in paths},
        kind=args.kind,
        inputs={k: digest(p) for k, p in items},
        bands=args.bands,
    )
    args.dest.mkdir(exist_ok=False, parents=True)
    (args.dest / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    with (args.dest / "rows.jsonl").open("x") as out:
        for i, (key, p) in enumerate(items):
            x, r = sf.read(p, dtype="int16")
            if r != 16000 or x.ndim != 1 or digest(p) != plan["inputs"][key]:
                raise ValueError("Unexpected input")
            for band in args.bands:
                row = await check(model, encode(x, band))
                print(json.dumps(dict(id=key, band=band, **row)), file=out, flush=True)
            if i % 250 == 0:
                print(i + 1, len(items), flush=True)
    if {p.name: digest(p) for p in paths} != plan["hashes"]:
        raise ValueError("Source changed")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("kind", choices=("commands", "short", "dev", "test", "conversation"))
    cli.add_argument("dest", type=Path)
    cli.add_argument("--bands", nargs="+", choices=("linear", "PCMU"), default=("linear", "PCMU"))
    asyncio.run(run(cli.parse_args()))
