"""Matched comparisons of local decoders. Only full audio windows, no turn timing.

The retry-if-empty policy is an offline counterfactual on a frozen pair of
recognitions. It cannot earn credit in a browser call or influence reference
selection. A changed transcript must be evaluated even when edit counts tie.
"""

import argparse
import json
from collections import defaultdict
from pathlib import Path

from bench.decoder_screen import spelling
from bench.development import sheet
from bench.transcription import edits, words
from bench.trial import sha


def read(out):
    plan = json.loads((out / "plan.json").read_text())
    if "bundle" in plan and sha(out / "decoder.pyz") != plan["bundle"]:
        raise ValueError("Decoder changed")
    for source, digest in plan["inputs"].items():
        if sha(Path(source)) != digest:
            raise ValueError("Changed caller material")
    schedule = (dict(s, model=m) for m in plan["models"] for s in plan["samples"])
    with (out / "results.jsonl").open() as f:
        for line, planned in zip(f, schedule, strict=True):
            row = json.loads(line)
            if {k: row[k] for k in planned} != planned:
                raise ValueError("Observation differs from schedule")
            yield dict(row, dither=row.get("dither", plan.get("dither_level", 0)))


def policy(raw, dithered, name):
    if name == "raw":
        return raw, 1
    if name == "dither":
        return dithered, 1
    if name != "retry_empty":
        raise ValueError("Unknown selection")
    if raw.strip():
        return raw, 1
    return dithered, 2


def trial(reference, text):
    ref, heard = words(reference), words(text)
    refn, heardn = spelling(reference), spelling(text)
    return dict(
        words=len(ref),
        normalized_words=len(refn),
        edits=edits(ref, heard),
        normalized_edits=edits(refn, heardn),
        empty=not text.strip(),
        exact=ref == heard,
        normalized_exact=refn == heardn,
    )


def pair(items):
    groups = defaultdict(dict)
    known = {}
    for r in items:
        key = (r["source"], r["turn"])
        if known.setdefault(key, r["reference"]) != r["reference"]:
            raise ValueError("Different references")
        a = groups[key + (r["codec"], r["model"])]
        if r["dither"] in a:
            raise ValueError("Repeated condition")
        a[r["dither"]] = r
    for (src, i, codec, m), arms in groups.items():
        if set(arms) != {0, 8}:
            raise ValueError("Missing original or changed audio")
        a, b = arms[0], arms[8]
        if a["sha256"] == b["sha256"] or a["seconds"] != b["seconds"]:
            raise ValueError("Invalid perturbation")
        base = trial(a["reference"], a["text"])
        for how in ("raw", "dither", "retry_empty"):
            content, count = policy(a["text"], b["text"], how)
            t = trial(a["reference"], content)
            yield dict(
                source=str(Path(src).parent),
                turn=i,
                codec=codec,
                model=m,
                policy=how,
                decodes=count,
                gained=t["exact"] and not base["exact"],
                lost=base["exact"] and not t["exact"],
                fewer_edits=t["edits"] < base["edits"],
                more_edits=t["edits"] > base["edits"],
                changed=words(a["text"]) != words(content),
                **t,
            )


def report(records):
    data = defaultdict(list)
    for r in records:
        data[tuple(r[k] for k in ("source", "codec", "model", "policy"))].append(r)
    for (s, c, m, p), rows in sorted(data.items()):
        counts = {
            k: sum(x[k] for x in rows)
            for k in (
                "words",
                "edits",
                "exact",
                "normalized_words",
                "normalized_edits",
                "normalized_exact",
                "empty",
                "decodes",
                "gained",
                "lost",
                "fewer_edits",
                "more_edits",
                "changed",
            )
        }
        yield dict(
            source=s,
            codec=c,
            model=m,
            policy=p,
            n=len(rows),
            **counts,
            wer=round(counts["edits"] / counts["words"], 6),
            normalized_wer=round(counts["normalized_edits"] / counts["normalized_words"], 6),
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("runs", nargs="+", type=Path)
    a = p.parse_args()
    detail = list(pair(r for d in a.runs for r in read(d)))
    results = list(report(detail))
    sheet(a.out, results)
    for r in results:
        print(
            *[
                r[k]
                for k in (
                    "source",
                    "codec",
                    "model",
                    "policy",
                    "exact",
                    "n",
                    "edits",
                    "empty",
                    "gained",
                    "lost",
                )
            ]
        )
