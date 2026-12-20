"""Prepare a predeclared, context-disjoint sample of spoken validation questions.

The controller reads input.json. Only its microphone and the supplied background
paragraph reach a worker. Recordings, labels and source material stay local.
"""

import argparse
import hashlib
import io
import json
from pathlib import Path

import numpy as np
import soundfile as sf

from bench.scoring import speech_regions
from bench.trial import sha

REVISION = "2a9aff6032a76185b98eff703144a2a896313e49"
URL = f"https://huggingface.co/datasets/yijingwu/HeySQuAD_human/resolve/{REVISION}/data/validation-00000-of-00002.parquet"
DIGEST = "c49d31ab316824d8bdb4ed377fbefc40fa8aa5038f60e57ad0ff0f0787f7466f"
SEED = "voice-2026-12-19-independent-calls"
COUNT = 24


def select(rows, count):
    # Exclusions are structural and independent of recognition or answers.
    def rank(row):
        return hashlib.sha256((SEED + "|" + row["id"]).encode()).digest()

    contexts = set()
    for item in sorted(rows, key=rank):
        context = item["context"].strip()
        if (
            item["is_impossible"]
            or not item["answers"]
            or not 120 <= len(context) <= 600
            or context in contexts
        ):
            continue
        metadata = sf.info(io.BytesIO(item["audio"]["bytes"]))
        if metadata.channels != 1 or not 1.5 <= metadata.duration <= 8:
            continue
        contexts.add(context)
        yield item
        if len(contexts) >= count:
            return
    raise ValueError("Insufficient eligible contexts")


def prepare(source, out):
    import pyarrow.parquet as pq

    if sha(source) != DIGEST:
        raise ValueError("Wrong validation shard")
    records = pq.ParquetFile(source)
    items = [row for batch in records.iter_batches(batch_size=64) for row in batch.to_pylist()]
    out.mkdir(parents=True, exist_ok=False)
    source_rows = []
    turns = []
    for ix, row in enumerate(select(items, COUNT), 1):
        x, rate = sf.read(io.BytesIO(row["audio"]["bytes"]), dtype="float32")
        if not np.isfinite(x).all() or max(abs(x)) == 0:
            raise ValueError("Unusable preselected waveform")
        # Peak normalization only. The entire clip, including pauses, is kept.
        x = x * (0.78 / np.max(np.abs(x)))
        name = f"{ix:02d}.flac"
        sf.write(out / name, x, rate, subtype="PCM_16")
        pcm, sr = sf.read(out / name, dtype="int16")
        marks = []
        for level in (0.003, 0.006, 0.010):
            spans = speech_regions(pcm, sr, floor=level)
            marks.append(round(spans[-1][1] * 1000 / sr, 3) if spans else None)
        if not marks[0]:
            raise ValueError("Missing endpoint. Retain selection and annotate manually.")
        turns.append(
            dict(file=name, text=row["question"], end_ms=marks[0], notes=row["context"].strip())
        )
        source_rows.append(
            dict(
                file=name,
                id=row["id"],
                reference=[x["text"] for x in row["answers"]],
                transcript=row["transcription"],
                end_marks_ms=marks,
                duration_ms=len(pcm) * 1000 / sr,
                sha256=sha(out / name),
            )
        )
    meta = dict(
        url=URL,
        revision=REVISION,
        sha256=DIGEST,
        seed=SEED,
        count=COUNT,
        attribution="Wu et al., HeySQuAD Human audio (CC BY 4.0), SQuAD text (CC BY-SA 4.0)",
        clips=source_rows,
    )
    for name, obj in (("input", dict(turns=turns)), ("review-only", meta)):
        (out / (name + ".json")).write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")
    print("Frozen inputs", COUNT, sha(out / "input.json"), sha(out / "review-only.json"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    prepare(args.source, args.out)
