"""Build single-use English questions with one source speaker ID per offer.

Read the pinned public SLUE-SQA-5 validation split without loading the long
article audio. Do not read a worker output. Only the unabridged paragraph goes
into call notes. Reference spans stay in review-only.json.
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

REVISION = "e2989c55a53593a8e39b8f8ebdb47ccaccbe484a"
DATASET = "https://huggingface.co/datasets/asapp/slue-phase-2"
SEED = "voice-sqa5-speakers-2026-12-19-v1"
COUNT = 24
DIGESTS = Path(__file__).with_name("sqa5-digests.json")
COLUMNS = [
    "question_id",
    "question_audio",
    "question_speaker_id",
    "raw_question_text",
    "raw_document_text",
    "document_id",
    "answer_spans",
]


def fingerprint(s):
    return " ".join(s.casefold().split()).strip("?.!")


def candidates(directory):
    import pyarrow.parquet as pq

    pins = json.loads(DIGESTS.read_text())
    if set(pins) != {f"validation-{i:05d}-of-00012.parquet" for i in range(12)}:
        raise ValueError("Expected the complete validation split")
    for name, digest in sorted(pins.items()):
        path = directory / name
        if sha(path) != digest:
            raise ValueError("Unverified speech split")
        offset = 0
        for batch in pq.ParquetFile(path).iter_batches(
            batch_size=8,
            columns=COLUMNS,
            use_threads=False,
        ):
            for row in batch.to_pylist():
                yield name, offset, row
                offset += 1


def select(records, exclude, count=COUNT):
    omit = {fingerprint(r[k]) for r in exclude for k in ("text", "notes") if r.get(k)}
    voices, texts, docs = set(), set(), set()
    ranked = []
    for path, i, row in records:
        q = row["raw_question_text"].strip()
        notes = row["raw_document_text"].strip()
        if not (
            row["question_speaker_id"]
            and row["question_id"]
            and q
            and 120 <= len(notes) <= 600
            and row["answer_spans"]["answer"]
        ):
            continue
        if omit.intersection({fingerprint(q), fingerprint(notes)}):
            continue
        source = row["question_audio"]["bytes"]
        info = sf.info(io.BytesIO(source))
        if info.channels != 1 or not 1.5 <= info.duration <= 8:
            continue
        key = SEED + "|" + row["question_id"]
        rank = hashlib.sha256(key.encode("utf-8")).digest()
        ranked.append((rank, path, i, row))
    selection = []
    for _, path, i, row in sorted(ranked, key=lambda item: item[:3]):
        speaker = row["question_speaker_id"]
        q = fingerprint(row["raw_question_text"])
        doc = row["document_id"]
        if speaker in voices or q in texts or doc in docs:
            continue
        voices.add(speaker)
        docs.add(doc)
        texts.add(q)
        selection.append((path, i, row))
        if len(selection) == count:
            return selection
    raise ValueError(f"Found only {len(selection)} distinct eligible question speakers")


def materialize(selection, out, excludes):
    out.mkdir(parents=True, exist_ok=False)
    turns, clips = [], []
    for n, (file, offset, row) in enumerate(selection, 1):
        data = row["question_audio"]["bytes"]
        x, sr = sf.read(io.BytesIO(data), dtype="float32")
        if not np.isfinite(x).all() or not np.max(abs(x)) or sr % 1000:
            raise ValueError("Selected utterance needs inspection")
        name = f"{n:02d}.flac"
        sf.write(out / name, x * (0.78 / np.max(abs(x))), sr, subtype="PCM_16")
        decoded, rate = sf.read(out / name, dtype="int16")
        marks = []
        for threshold in (0.003, 0.006, 0.010):
            detected = speech_regions(decoded, rate, floor=threshold)
            marks.append(round(detected[-1][1] * 1000 / rate, 3) if detected else None)
        if not marks[0]:
            raise ValueError("Annotate the selected utterance before collecting any calls")
        turns.append(
            dict(
                file=name,
                text=row["raw_question_text"].strip(),
                notes=row["raw_document_text"].strip(),
                end_ms=marks[0],
            )
        )
        clips.append(
            dict(
                file=name,
                id=row["question_id"],
                speaker=row["question_speaker_id"],
                document=row["document_id"],
                shard=file,
                source_index=offset,
                source_sha256=hashlib.sha256(data).hexdigest(),
                sha256=sha(out / name),
                duration_ms=len(decoded) * 1000 / rate,
                end_marks_ms=marks,
                reference=row["answer_spans"]["answer"],
            )
        )
    meta = dict(
        url=DATASET,
        revision=REVISION,
        seed=SEED,
        count=len(turns),
        clips=clips,
        digests_sha256=sha(DIGESTS),
        excluded=[sha(f) for f in excludes],
        attribution="SLUE-SQA-5. Question audio and text CC BY-SA 4.0 except "
        "TriviaQA Apache 2.0. Spoken Wikipedia paragraphs CC BY-SA 4.0.",
    )
    for name, obj in (("input", dict(turns=turns)), ("review-only", meta)):
        (out / (name + ".json")).write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
    print(
        "Prepared",
        len(clips),
        "distinct speakers",
        sha(out / "input.json"),
        sha(out / "review-only.json"),
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument("--exclude", type=Path, required=True, nargs="+")
    args = cli.parse_args()
    previous = [t for f in args.exclude for t in json.loads(f.read_text())["turns"]]
    materialize(select(candidates(args.directory), previous), args.out, args.exclude)


if __name__ == "__main__":
    main()
