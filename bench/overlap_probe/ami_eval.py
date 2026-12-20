"""Run every prepared AMI test clip once. Only audio and clock enter replay."""

import argparse
import csv
import io
import json
import re
from hashlib import sha256
from pathlib import Path

import numpy as np
import soundfile as sf

from .detector import Session
from .replay import check_lock, replay
from .signal_health import preflight

MANIFEST_DIGEST = "89725ae99c38e32c4bd3ad99413e0bfc7038570ae16a7cdf10aebfc22a8aacf5"


def records(folder):
    manifest = (folder / "labels.json").read_bytes()
    if sha256(manifest).hexdigest() != MANIFEST_DIGEST:
        raise ValueError("Expected the fixed four-shard AMI manifest")
    metadata = json.loads(manifest)
    # Discard all semantic fields and metadata before opening any audio.
    inputs = [(item["uid"], item["sha256"]) for item in metadata["records"]]
    del metadata, manifest
    if len(inputs) != 2363 or len({uid for uid, _ in inputs}) != 2363:
        raise ValueError("Inconsistent sample count")
    for uid, digest in inputs:
        if not re.fullmatch("[0-9a-f]{24}", uid):
            raise ValueError("Invalid AMI identifier")
        payload = (folder / (uid + ".flac")).read_bytes()
        if sha256(payload).hexdigest() != digest:
            raise ValueError("Unexpected AMI file hash")
        x, sr = sf.read(io.BytesIO(payload), dtype="int16")
        if x.ndim != 1 or sr != 16000 or len(x) == 0:
            raise ValueError("Expected nonempty 16 kHz mono")
        yield uid, x


def evaluate(engine, x, timings=None):
    # As with the synthetic benchmark, only an external event source sees
    # reference boundaries. There is no amplitude-based filtering or trimming.
    samples = np.pad(x, (3200, 9600))
    start = 200 + 140
    end = 200 + ((len(x) + 159) // 160) * 10 + 190
    return replay(engine, samples, start, end, 80, timings=timings)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder", type=Path)
    ap.add_argument("output", type=Path)
    args = ap.parse_args()
    check_lock()
    preflight(records(args.folder), name="AMI PCM16", report=args.output.with_suffix(".preflight.json"))
    engine = Session()
    stats = {"infer": [], "finish": []}
    with args.output.open("w", newline="") as out:
        writer = None
        for n, (uid, x) in enumerate(records(args.folder), 1):
            result = evaluate(engine, x, timings=stats)
            row = dict(uid=uid, samples=len(x), **result)
            if writer is None:
                writer = csv.DictWriter(out, fieldnames=list(row))
                writer.writeheader()
            writer.writerow(
                {k: int(v) if isinstance(v, (bool, np.bool_)) else v for k, v in row.items()}
            )
            if n % 250 == 0:
                out.flush()
                print("completed", n, flush=True)
    print("completed", n, flush=True)
    for k, vals in stats.items():
        print(
            k,
            len(vals),
            "us p50 p95 p99 max",
            np.round(np.percentile(vals, [50, 95, 99, 100]) / 1000, 2),
        )


if __name__ == "__main__":
    main()
