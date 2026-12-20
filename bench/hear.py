"""Listen to shuffled audit clips in short groups, away from the live call.

Produce a mono WAV with silence between items. Do not use this montage to
score timing. It trims external silence only and preserves every segment.
"""

import argparse
import csv
import io
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from bench.trial import sha


def group(folder, first, stop):
    with (folder / "review.csv").open(newline="") as file:
        records = list(csv.DictReader(file))
    if not 1 <= first <= stop <= len(records):
        raise ValueError("Use one-based inclusive row numbers")
    waves = []
    for i in range(first - 1, stop):
        row = records[i]
        source = folder / (row["uid"] + ".flac")
        if row["clip_sha256"] != sha(source):
            raise ValueError("Clip changed")
        x, sr = sf.read(source)
        if sr not in (48000, 8000) or x.ndim != 1:
            raise ValueError("Expected a mono caller return")
        active = np.flatnonzero(abs(x) >= 0.001)
        if active.size:
            a = max(0, active[0] - sr // 5)
            b = active[-1] + sr // 5
            x = resample_poly(x[a:b], 16000, sr)
        else:
            x = np.zeros(8000)
        waves.extend((x, np.zeros(9600)))
    return records[first - 1 : stop], np.concatenate(waves)


def encode(samples):
    stream = io.BytesIO()
    sf.write(stream, samples, 16000, format="WAV")
    return stream.getvalue()


def main():
    import base64

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("first", type=int)
    parser.add_argument("stop", type=int)
    parser.add_argument("--file", type=Path, help="Write a WAV instead of printing encoded audio")
    args = parser.parse_args()
    records, x = group(args.folder, args.first, args.stop)
    for i, row in enumerate(records, args.first):
        print(i, row["uid"], row["question"], "|", row["heard"], flush=True)
    data = encode(x)
    if args.file:
        with args.file.open("xb") as f:
            f.write(data)
    else:
        print(base64.b64encode(data).decode("ascii"))


if __name__ == "__main__":
    main()
