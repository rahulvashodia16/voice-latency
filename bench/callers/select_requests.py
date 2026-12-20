"""Recover a second, independent set of requests from the original public speech corpus.

Run in an isolated environment with pyarrow, numpy and soundfile. This script is strictly
for the evaluator. The voice workers receive only the audio from the browser.
"""
import argparse
import hashlib
import io
import json
import re
from pathlib import Path

import numpy as np
import soundfile as sf

SOURCE_SHA256 = "8888634e74784d26f2dce6a21d77af58280b94032d685b98b1fac172c1bfa7ce"
QUESTIONS = r"what|where|how|who|when|why|which|whose|is|are|can|could|will|would|should|do|does|did|have|has"
REQUESTS = r"please|tell|explain|give|find|describe|show|set|add|call|send"
OMITTED = {
    "fragment or unclear speech": {30, 44, 99, 158, 190, 346, 419, 449, 608, 754, 767, 794, 834, 852, 946},
    "spoken identifiers": {41, 191},
    "safety, financial or irreversible action": {338, 454, 546, 685, 854, 970},
}


def select(rows):
    groups = {}
    eligible = set()
    for n, r in enumerate(rows):
        text = r["transcription"].strip()
        if text.endswith("?") or not 1 <= r["duration_seconds"] <= 6.5:
            continue
        for label, lead in (("question", QUESTIONS), ("request", REQUESTS)):
            if not re.match(r"^(?:" + lead + r")\b", text, re.I):
                continue
            eligible.add(n)
            if not any(n in items for items in OMITTED.values()):
                groups.setdefault(label, []).append(n)
    if len(eligible) != 60 or not set.union(*OMITTED.values()) <= eligible:
        raise ValueError("Input differs from the reviewed selection")
    chosen = {}
    for label, items in groups.items():
        if len(items) < 12:
            raise ValueError(f"Too few {label} clips")
        for n in sorted(items, key=lambda i: hashlib.sha256(rows[i]["sample_id"].encode()).digest())[:12]:
            chosen[n] = label
    return chosen


def prepare(source, output):
    import pyarrow.parquet as pq

    with source.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != SOURCE_SHA256:
            raise ValueError("Unexpected Pipecat data file")
    data = pq.ParquetFile(source)
    rows = data.read(columns=["sample_id","duration_seconds","transcription"]).to_pylist()
    choices = select(rows)
    output.mkdir(parents=True, exist_ok=False)
    turns = []
    i = 0
    for batch in data.iter_batches(batch_size=12,columns=["audio"]):
        for item in batch.to_pylist():
            if i in choices:
                x, rate = sf.read(io.BytesIO(item["audio"]["bytes"]), dtype="float32")
                if rate != 16000 or x.ndim != 1:
                    raise ValueError("Expected 16 kHz mono input")
                name = f"{i}.flac"
                sf.write(output / name, x * (0.78 / np.abs(x).max()), rate, subtype="PCM_16")
                turns.append(dict(index=i, sample_id=rows[i]["sample_id"], kind=choices[i],
                                  text=rows[i]["transcription"], file=name))
            i += 1
    if len(turns) != 24:
        raise ValueError("Incomplete selection")
    # Speech endpoints are marked by inspecting each waveform before any agent test.
    (output / "unmarked.json").write_text(json.dumps(dict(turns=turns),indent=2)+"\n")


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("file",type=Path)
    p.add_argument("out",type=Path)
    args=p.parse_args()
    prepare(args.file, args.out)
