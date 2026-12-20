"""Prepare the remainder of Pipecat's fixed public STT corpus for local ASR only.

Excludes every previous source utterance by recording ID, normalized transcript
or identical samples. Uses the file boundary for full-window decoding ONLY.
Never use these marks to report turn timing or for live model decisions.
"""

import argparse
import hashlib
import io
import json
from pathlib import Path

import numpy as np
import soundfile as sf

from bench.callers.select_requests import SOURCE_SHA256
from bench.transcription import words
from bench.trial import sha
from control.rooms import ROOT


def fingerprint(x):
    pcm = np.rint(np.clip(x * 32768, -32768, 32767)).astype("<i2")
    return hashlib.sha256(pcm.tobytes()).hexdigest()


def prior():
    ids, refs, audio = set(), set(), set()
    for name in ("public", "requests"):
        folder = ROOT / "bench/callers" / name
        rows = json.loads((folder / "input.json").read_text())["turns"]
        for r in rows:
            ids.add(r["sample_id"])
            refs.add(tuple(words(r["text"])))
            x, _ = sf.read(folder / r["file"], dtype="float32")
            audio.add(fingerprint(x))
    if len(ids) != 55:
        raise ValueError("Changed prior selection")
    return ids, refs, audio


def build(source, out):
    import pyarrow.parquet as pq

    if sha(source) != SOURCE_SHA256:
        raise ValueError("Unexpected source")
    data = pq.ParquetFile(source)
    if data.metadata.num_rows != 1000:
        raise ValueError("Unexpected sample count")
    ids, refs, audio = prior()
    out.mkdir(exist_ok=False, parents=True)
    counts = dict(prior=0, repeated_text=0, duplicate_audio=0, unscorable=0)
    tracks = []
    index = 0
    seen = set()
    for batch in data.iter_batches(batch_size=20, columns=["sample_id", "transcription", "audio"]):
        for item in batch.to_pylist():
            index += 1
            sample_id = item["sample_id"]
            transcript = item["transcription"].strip()
            ref = tuple(words(transcript))
            if sample_id in ids:
                counts["prior"] += 1
                continue
            if ref in refs:
                counts["repeated_text"] += 1
                continue
            x, rate = sf.read(io.BytesIO(item["audio"]["bytes"]), dtype="float32")
            if x.ndim != 1 or rate != 16000 or not 0 < len(x) <= rate * 30 or not np.isfinite(x).all():
                raise ValueError("Unexpected source audio format")
            if not ref:
                counts["unscorable"] += 1
                continue
            key = fingerprint(x)
            if key in audio or key in seen:
                counts["duplicate_audio"] += 1
                continue
            seen.add(key)
            f = out / f"{index:04d}.flac"
            sf.write(f, x, rate, subtype="PCM_16")
            # Integer sample-derived limit, no external endpoint annotations.
            tracks.append(
                dict(
                    sample_id=sample_id,
                    text=transcript,
                    file=f.name,
                    end_ms=len(x) * 1000 / rate,
                    sha256=sha(f),
                )
            )
    if counts["prior"] != 55 or len(tracks) + sum(counts.values()) != 1000:
        raise ValueError("Lost previous IDs or unaccounted clip")
    data = dict(source=SOURCE_SHA256, excluded=counts, scope="ASR only, file boundaries", turns=tracks)
    (out / "input.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return counts, len(tracks)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    print(build(args.source, args.out))
