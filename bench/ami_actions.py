"""AMI dialog acts for an independent, local-only headset speech diagnostic.

These are single, isolated utterances, not natural bot overlap or release
evidence. Join the source annotations by speaker, start AND end. Keep the
original audio including spill and nonverbal sounds. Labels never drive
the detector. AMI corpus and dialogue acts, CC BY 4.0. See results notes for
attribution and scope.
"""

import argparse
import hashlib
import io
import json
import re
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import soundfile as sf

from bench.trial import sha
from scripts.models import fetch

MASK = "{http://nite.sourceforge.net/}id"
ANN = "https://groups.inf.ed.ac.uk/ami/AMICorpusAnnotations/ami_public_manual_1.6.2.zip"
MANUAL = "b56e5babb2496b8795deeeda7e71178d7fbc9963f94276cf2a3f4b56ebbc9f9d"
REVISION = "46f28f2503e2ec48f8867a84eef356c70476beab"
SOURCE = "https://huggingface.co/datasets/edinburghcstr/ami/resolve/" + REVISION + "/ihm/"
TEST = (
    "d95920dccc6924c15215239461bf5d1152fe07c9c61add073bd12da26dd602e0",
    "07a2b1c407cf36bc1e66c1362b0248ed32c897edc2a116549d1dc6b456dc2325",
    "83cde21e55fc884295585327b0ee334cba47ad53bdb787dd5f97437067aca5f8",
    "3312bb79400ddef62d5a0097e124dfabe86a693b4643e7fef7d72a62588280d7",
)


def key(meeting, speaker, start, end):
    return (meeting, speaker, round(float(start) * 1000), round(float(end) * 1000))


def group(label):
    if label == 1:
        return "backchannel"
    if label in {5, 6, 7, 8, 11, 13, 15}:
        return "question_offer_or_negative"
    if label == 4:
        return "inform"
    return "other"


def actions(z, meetings):
    clips = {}
    unmatched = Counter()
    for scene in ElementTree.fromstring(z.read("corpusResources/meetings.xml")):
        meeting = scene.get("observation")
        if meeting not in meetings:
            continue
        for speaker in scene.findall("speaker"):
            name = speaker.get("global_name")
            tag = meeting + "." + speaker.get("nxt_agent")
            da = f"dialogueActs/{tag}.dialog-act.xml"
            if da not in z.namelist():
                unmatched["no_annotation"] += 1
                continue
            words = list(ElementTree.fromstring(z.read(f"words/{tag}.words.xml")))
            offset = {w.get(MASK): i for i, w in enumerate(words)}
            for turn in ElementTree.fromstring(z.read(da)):
                pointers = [a.get("href") for a in turn if a.get("role") == "da-aspect"]
                spans = [a.get("href") for a in turn if a.tag.endswith("}child")]
                if len(pointers) != 1 or len(spans) != 1:
                    unmatched["compound"] += 1
                    continue
                refs = re.findall(r"id\(([^()]+)\)", spans[0])
                cat = re.search(r"id\(ami_da_(\d+)\)", pointers[0])
                if not refs or any(r not in offset for r in refs) or not cat:
                    unmatched["unknown"] += 1
                    continue
                t = words[offset[refs[0]] : offset[refs[-1]] + 1]
                interval = [
                    a
                    for a in t
                    if a.tag == "w"
                    and a.get("punc") != "true"
                    and a.get("starttime")
                    and a.get("endtime")
                ]
                if not interval:
                    unmatched["no_speech"] += 1
                    continue
                k = key(meeting, name, interval[0].get("starttime"), interval[-1].get("endtime"))
                value = int(cat[1])
                if k in clips:
                    value = None
                    unmatched["duplicate"] += 1
                clips[k] = value
    return clips, unmatched


def pcm16(payload):
    # libsndfile does not rescale normalized floating-point WAVs when
    # directly requesting an integer dtype. Convert both input types via
    # float to preserve PCM16 samples, including the most negative one.
    source, sr = sf.read(io.BytesIO(payload), dtype="float32")
    if sr != 16000 or source.ndim != 1 or not len(source) or not np.isfinite(source).all():
        raise ValueError("Expected finite mono 16 kHz speech")
    return np.rint(np.clip(source, -1, 32767 / 32768) * 32768).astype("<i2")


def build(root, out, shards=4):
    import pyarrow.parquet as pq

    files = []
    fetch(ANN, root / "manual.zip", MANUAL)
    for i, digest in enumerate(TEST[:shards]):
        f = root / f"test-{i:05d}-of-00004.parquet"
        fetch(SOURCE + f.name, f, digest)
        files.append(f)
    meetings = {
        m for f in files for m in pq.read_table(f, columns=["meeting_id"])["meeting_id"].to_pylist()
    }
    with zipfile.ZipFile(root / "manual.zip") as z:
        labels, miss = actions(z, meetings)
    records = []
    out.mkdir(parents=True, exist_ok=False)
    denominator = Counter()
    peaks = []
    seen = set()
    for f in files:
        for batch in pq.ParquetFile(f).iter_batches(32):
            for r in batch.to_pylist():
                denominator["all"] += 1
                k = key(r["meeting_id"], r["speaker_id"], r["begin_time"], r["end_time"])
                duration = k[3] - k[2]
                if not 150 <= duration <= 1500:
                    denominator["duration"] += 1
                    continue
                label = labels.get(k)
                if not label:
                    denominator["no_exact_match"] += 1
                    continue
                uid = hashlib.sha256(r["audio_id"].encode()).hexdigest()[:24]
                if uid in seen:
                    raise ValueError("Duplicate recording")
                seen.add(uid)
                x = pcm16(r["audio"]["bytes"])
                peaks.append(int(abs(x.astype(np.int32)).max()))
                if abs(len(x) - duration * 16) > 160:
                    raise ValueError(("Unexpected audio", len(x), duration))
                dest = out / (uid + ".flac")
                sf.write(dest, x, 16000, subtype="PCM_16")
                records.append(
                    dict(
                        uid=uid,
                        source=r["audio_id"],
                        speaker=k[1],
                        meeting=k[0],
                        text=r["text"],
                        label=label,
                        group=group(label),
                        duration=duration,
                        sha256=sha(dest),
                    )
                )
                denominator["included"] += 1
    if peaks and np.median(peaks) <= 1:
        raise ValueError("Unexpectedly silent corpus. Check sample format.")
    print("PCM peaks, p0/p50/p95/p100", np.percentile(peaks, [0, 50, 95, 100]) if peaks else [])
    manifest = dict(
        revision=REVISION,
        manual=MANUAL,
        shards=TEST[:shards],
        annotations=dict(miss),
        criteria=dict(denominator),
        records=records,
    )
    (out / "labels.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(denominator, len(set(r["speaker"] for r in records)), Counter(r["group"] for r in records))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--shards", type=int, choices=[1, 4], default=4)
    args = p.parse_args()
    build(args.source, args.out, args.shards)
