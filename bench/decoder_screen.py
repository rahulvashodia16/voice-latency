"""Compare full-window local ASR on identical wideband and simulated PCMU speech.

The acoustic converter has no packet loss and no pacing. Timings here are
inference only, after receiving a whole recording. They are not call timings.
"""

import argparse
import audioop
import hashlib
import json
import random
import struct
import subprocess
import zipfile
from collections import defaultdict
from pathlib import Path
from statistics import median

import numpy as np
from scipy.signal import resample_poly

from bench.development import sheet
from bench.device import read_inputs
from bench.transcription import edits, words
from bench.trial import durable, sha
from control.rooms import ROOT, child_env
from scripts.alternate_asr import VERSIONS
from scripts.models import PARAKEET

ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "zero ten twenty thirty forty fifty sixty seventy eighty ninety".split()


def numeric(word):
    """Secondary score accepting common equivalent digit spellings. No substitutions of words."""
    if not word.isascii() or not word.isdigit() or len(word) > 3:
        return [word]
    n = int(word)
    if word.startswith("0"):
        return [ONES[int(digit)] for digit in word]
    if n < 20:
        return [ONES[n]]
    head = [TENS[n // 10]] if n < 100 else [ONES[n // 100], "hundred"]
    rest = n % 10 if n < 100 else n % 100
    return head + (numeric(str(rest)) if rest else [])


def spelling(text):
    return [t for w in words(text) for t in numeric(w)]


def variant(signal, narrow):
    def pcm(x):
        return np.clip(np.rint(x * 32768), -32768, 32767).astype("<i2").tobytes()

    if not narrow:
        return pcm(signal)
    wire = audioop.lin2ulaw(pcm(resample_poly(signal, 1, 2)), 2)
    x = np.frombuffer(audioop.ulaw2lin(wire, 2), dtype="<i2").astype(np.float32) / 32768
    return pcm(resample_poly(x, 2, 1))


def prepare(inputs, dither_level=0, *, compare=False):
    if compare:
        if not dither_level:
            raise ValueError("Choose a positive dither level for a comparison")
        yield from prepare(inputs, 0)
    for source in inputs:
        scenario, clips = read_inputs(source, 16000)
        for i, (r, x) in enumerate(zip(scenario["turns"], clips, strict=True), 1):
            if r.get("sha256") and sha(source.parent / r["file"]) != r["sha256"]:
                raise ValueError("Changed source recording")
            for narrow in (False, True):
                pcm = variant(x, narrow)
                if dither_level:
                    from workers.recognize import dither

                    y = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
                    pcm = variant(dither(y, dither_level), False)
                yield (
                    dict(
                        source=str(source),
                        turn=i,
                        codec="PCMU" if narrow else "linear",
                        dither=dither_level,
                        reference=r["text"],
                        seconds=round(len(pcm) / 32000, 3),
                        sha256=hashlib.sha256(pcm).hexdigest(),
                    ),
                    pcm,
                )


def run(out, inputs, models, dither_level=0, *, compare=False):
    samples = list(prepare(inputs, dither_level, compare=compare))
    random.Random(891).shuffle(samples)
    out.mkdir(parents=True, exist_ok=False)
    # The offline sweep can take a while. Pin both local decoder modules before
    # the first inference so a live worker change cannot alter the comparison.
    bundle = out / "decoder.pyz"
    with zipfile.ZipFile(bundle, "x") as z:
        z.writestr(
            "__main__.py", "import sys\nfrom workers.check_speech import serve\nserve(sys.argv[1])\n"
        )
        z.writestr("workers/__init__.py", "")
        for module in ("check_speech", "recognize"):
            z.write(ROOT / "workers" / (module + ".py"), "workers/" + module + ".py")
    plan = dict(
        bundle=sha(bundle),
        screen=sha(Path(__file__)),
        inputs={str(f): sha(f) for f in inputs},
        models=models,
        dither_level=dither_level,
        compare=compare,
        decoder=sha(ROOT / "workers/check_speech.py"),
        recognize=sha(ROOT / "workers/recognize.py"),
        samples=[s for s, _ in samples],
    )
    (out / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    with (out / "results.jsonl").open("x") as f:
        for version in models:
            names = PARAKEET if version == "small" else VERSIONS[version][1]
            root = ROOT / ".local/models" / ("parakeet" if version == "small" else "parakeet-" + version)
            if any(sha(root / k) != v for k, v in names.items()):
                raise ValueError("Unverified model")
            with subprocess.Popen(
                [ROOT / "workers/pipecat/.venv/bin/python", "-I", bundle, version],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                env=child_env(),
            ) as p:
                if p.stdout.readline() != b"ready\n":
                    raise RuntimeError("No decoder")
                for sample, pcm in samples:
                    p.stdin.write(struct.pack("<I", len(pcm)) + pcm)
                    p.stdin.flush()
                    r = json.loads(p.stdout.readline())
                    durable(f, dict(sample, model=version, **r))
            print("Decoded", len(samples), version, flush=True)


def report(out):
    plan = json.loads((out / "plan.json").read_text())
    if "bundle" in plan and sha(out / "decoder.pyz") != plan["bundle"]:
        raise ValueError("Changed acoustic decoder")
    r = [json.loads(line) for line in (out / "results.jsonl").read_text().splitlines()]
    expected = [dict(s, model=v) for v in plan["models"] for s in plan["samples"]]
    groups = defaultdict(list)
    for row, s in zip(r, expected, strict=True):
        if {k: row[k] for k in s} != s:
            raise ValueError("Changed schedule")
        ref, heard = row["reference"], row["text"]
        row["words"] = len(words(ref))
        row["raw"] = edits(words(ref), words(heard))
        row["canonical"] = edits(spelling(ref), spelling(heard))
        groups[
            (
                str(Path(row["source"]).parent),
                row["codec"],
                row["model"],
                row.get("dither", plan.get("dither_level", 0)),
            )
        ].append(row)
    sheet(out / "detail.csv", r)
    for (source, codec, model, dither), rows in groups.items():
        yield dict(
            source=source,
            codec=codec,
            model=model,
            dither=dither,
            n=len(rows),
            words=sum(x["words"] for x in rows),
            raw_edits=sum(x["raw"] for x in rows),
            canonical_edits=sum(x["canonical"] for x in rows),
            exact=sum(x["canonical"] == 0 for x in rows),
            p50_ms=median(x["ms"] for x in rows),
            p95_ms=round(float(np.percentile([x["ms"] for x in rows], 95)), 2),
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("inputs", type=Path, nargs="+")
    p.add_argument("--models", nargs="+", choices=["small", *VERSIONS], default=["small", "v2", "v3"])
    p.add_argument("--dither", type=int, default=0, choices=range(33))
    p.add_argument("--compare", action="store_true", help="Include original input as well as dither")
    a = p.parse_args()
    run(a.out, a.inputs, a.models, a.dither, compare=a.compare)
    sheet(a.out / "summary.csv", list(report(a.out)))
