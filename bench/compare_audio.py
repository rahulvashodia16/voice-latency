"""Build a private, offline audio comparison from an adjudicated bench.study_report.

Run after review. REPORT contains summary.json and turns.json. STUDY is the
original study folder containing <run>/<label>.flac. No provider or manifest
access. The exported HTML includes voices and reviewer notes.
"""

import argparse
import base64
import hashlib
import io
import json
import os
from collections import defaultdict
from pathlib import Path

import numpy as np
import soundfile as sf

# Source notices match bench.speakers and bench.heldout. Keep the generator
# standalone so importing it never loads a worker, provider, or data pipeline.
CC = "https://creativecommons.org/licenses/"
HF = "https://huggingface.co/datasets/"
SOURCES = {
    "slue-sqa-5": {
        "text": (
            "SLUE-SQA-5, validation split, ASAPP and contributors. Question audio and "
            "text use CC BY-SA 4.0, except TriviaQA under Apache 2.0. Spoken Wikipedia "
            "paragraphs use CC BY-SA 4.0. Adapted CC BY-SA material retains that license."
        ),
        "links": [
            ("SLUE dataset card", HF + "asapp/slue-phase-2"),
            ("Source revision", HF + "asapp/slue-phase-2/tree/e2989c55a53593a8e39b8f8ebdb47ccaccbe484a"),
            ("CC BY-SA 4.0", CC + "by-sa/4.0/"),
            ("Apache 2.0", "https://www.apache.org/licenses/LICENSE-2.0"),
        ],
    },
    "heysquad": {
        "text": (
            "Wu et al., HeySQuAD Human, validation split. Question audio uses CC BY 4.0. "
            "SQuAD text and adaptations of that text use CC BY-SA 4.0."
        ),
        "links": [
            ("HeySQuAD dataset card", HF + "yijingwu/HeySQuAD_human"),
            (
                "Source revision",
                HF + "yijingwu/HeySQuAD_human/tree/2a9aff6032a76185b98eff703144a2a896313e49",
            ),
            ("CC BY 4.0", CC + "by/4.0/"),
            ("CC BY-SA 4.0", CC + "by-sa/4.0/"),
        ],
    },
}
FIELDS = (
    "uid arm index worker run label question failures recorded reviewed aligned "
    "correct success fast early timed quality opening complete safe note ms "
    "strict central_success robust low center high raw route rate caller_start "
    "end first heard proposed request recording interrupted"
).split()


def b64(data):
    return base64.b64encode(data).decode("ascii")


def preview(pcm, rate):
    """One equal-gain mix, no per-track normalization, gating, or silence removal."""
    mixed = pcm.mean(axis=1, dtype=np.float32) / 32768
    # A seekable stream lets LAME write its encoder delay and padding. With
    # libsndfile 1.2.2 these settings give 64 kb/s at 48 kHz or 32 kb/s at 8 kHz.
    out = io.BytesIO()
    sf.write(
        out,
        mixed,
        rate,
        format="MP3",
        bitrate_mode="CONSTANT",
        compression_level=0.87 if rate >= 32000 else 0.55,
    )
    # Derive the envelopes from each original channel, before the MP3 stage.
    # Quantize both with the same full-scale reference. Promote before abs(-32768).
    count = min(len(pcm), 2400)
    bins = np.arange(count, dtype=np.int64) * len(pcm) // count
    peaks = np.maximum.reduceat(np.abs(pcm.astype(np.int32)), bins, axis=0)
    trace = ((peaks * 255 + 16384) // 32768).astype("u1")
    return {"mp3": b64(out.getvalue()), "peaks": b64(trace.tobytes())}


def attach(study, rows):
    """Hash a complete stereo call once and partition it at successive caller starts."""
    run, label = rows[0]["run"], rows[0]["label"]
    for part in (run, label):
        if not part or part in (".", "..") or Path(part).name != part:
            raise ValueError("Invalid recording path")
    path = study / run / (label + ".flac")
    if path.resolve() != study.resolve() / run / path.name:
        raise ValueError("Unexpected recording location")
    raw = path.read_bytes()
    if {r["recording"] for r in rows} != {hashlib.sha256(raw).hexdigest()}:
        raise ValueError(f"Changed recording {run}/{label}")
    with sf.SoundFile(io.BytesIO(raw)) as src:
        if src.format != "FLAC" or src.channels != 2 or src.subtype != "PCM_16":
            raise ValueError(f"Expected original stereo PCM16 FLAC for {run}/{label}")
        if {r["rate"] for r in rows} != {src.samplerate}:
            raise ValueError(f"Inconsistent sample rate for {run}/{label}")
        turns = sorted(rows, key=lambda r: r["index"])
        for i, row in enumerate(turns):
            # Retain pre-roll on the first turn, including premature returns.
            start = 0 if not i else row["caller_start"]
            stop = turns[i + 1]["caller_start"] if i + 1 < len(turns) else len(src)
            first = row["first"]
            if not (
                0 <= start <= row["caller_start"] < row["end"] <= stop <= len(src)
                and (first is None or row["caller_start"] <= first < stop)
            ):
                raise ValueError(f"Invalid recording boundaries for {row['uid']}")
            row.update(
                start=start, stop=stop, **preview(src.read(stop - start, dtype="int16"), src.samplerate)
            )


def pairs(summary, turns, study):
    """Preserve all offered turns and the published decisions, including failures."""
    arms = list(summary["arms"])
    groups, calls, ids = defaultdict(dict), defaultdict(list), set()
    for source in turns:
        row = {k: source[k] for k in FIELDS if k in source}
        arm = row["arm"]
        key = row["index"], row["worker"]
        if arm not in arms or arm in groups[key] or row["uid"] in ids:
            raise ValueError(f"Unknown or duplicate offer {key}")
        ids.add(row["uid"])
        if any(type(row[k]) is not bool for k in ("recorded", "reviewed", "correct", "success")):
            raise ValueError("Expected adjudicated outcomes")
        if row["recorded"] and not (row["reviewed"] and row["note"].strip()):
            raise ValueError("Complete listening review required")
        if row["recorded"]:
            calls[row["run"], row["label"]].append(row)
        identity = tuple(source.get(k) for k in ("question", "unit", "route", "manifest", "waveform"))
        groups[key][arm] = identity, row

    result = []
    for key, group in sorted(groups.items()):
        if group.keys() != summary["arms"].keys() or len({v[0] for v in group.values()}) != 1:
            raise ValueError(f"Incomplete or unmatched pair {key}")
        result.append([group[arm][1] for arm in arms])
    strict = {bool(r.get("strict")) for r in turns}
    if not result or len(strict) != 1:
        raise ValueError("Expected one nonempty study")
    for i, arm in enumerate(arms):
        expected = summary["arms"][arm]["all"]
        counts = dict(
            offered=len(result),
            correct=sum(group[i]["correct"] for group in result),
            correct_in_time=sum(group[i]["success"] for group in result),
            unrecorded=sum(not group[i]["recorded"] for group in result),
        )
        if any(expected[k] != v for k, v in counts.items()):
            raise ValueError(f"Summary differs from offers for {arm}")
    for call in calls.values():
        attach(study, call)
    return result


def build(report, study, output, *, title="Voice response comparison", dataset=None, attribution=""):
    if output.exists():
        raise FileExistsError(output)
    summary, turns = ((report / f"{name}.json").read_bytes() for name in ("summary", "turns"))
    data = dict(
        title=title,
        groups=pairs(json.loads(summary), json.loads(turns), study),
        source=SOURCES.get(dataset),
        attribution=attribution,
        summaryHash=hashlib.sha256(summary).hexdigest(),
        turnsHash=hashlib.sha256(turns).hexdigest(),
    )
    # Never interpolate report text into markup or executable JavaScript.
    packed = json.dumps(data, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    with output.open("x", encoding="utf-8") as dst:
        dst.write(template.replace("<!--REPORT-->", packed))
    return len(data["groups"])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("report", type=Path)
    cli.add_argument("study", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--title", default="Voice response comparison")
    cli.add_argument("--dataset", choices=SOURCES)
    cli.add_argument("--attribution", default="", help="Additional source credit or adaptation notice")
    args = cli.parse_args()
    if hasattr(os, "nice"):
        os.nice(10)
    count = build(**vars(args))
    print(f"{args.output} · {count} matched turns · {args.output.stat().st_size / 2**20:.1f} MiB")


if __name__ == "__main__":
    main()
