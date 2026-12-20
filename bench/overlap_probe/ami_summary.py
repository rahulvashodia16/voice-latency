"""Join AMI act labels to a *completed* score file. No model or worker import."""

import argparse
import csv
import json
import re
import zipfile
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from statistics import mean
from xml.etree import ElementTree

import numpy as np

MANUAL = "b56e5babb2496b8795deeeda7e71178d7fbc9963f94276cf2a3f4b56ebbc9f9d"
MASK = "{http://nite.sourceforge.net/}id"
POLICIES = ("opened", "admitted", "network", "high", "nasal", "acoustic", "final_joint", "joint")
NEGATIVE = {
    "no",
    "nope",
    "nah",
    "not",
    "never",
    "neither",
    "nor",
    "nobody",
    "nothing",
    "nowhere",
    "cannot",
}


def ontology(path):
    if sha256(path.read_bytes()).hexdigest() != MANUAL:
        raise ValueError("Unexpected AMI manual")
    with zipfile.ZipFile(path) as archive:
        root = ElementTree.fromstring(archive.read("ontologies/da-types.xml"))
    result = {}
    for tag in root.iter("da-type"):
        m = re.fullmatch("ami_da_([0-9]+)", tag.get(MASK, ""))
        if m:
            result[int(m[1])] = tag.get("gloss")
    assert result[1] == "Backchannel" and result[4] == "Inform" and result[15] == "Be-Negative"
    assert {k for k, v in result.items() if v.startswith("Elicit-")} == {5, 8, 11, 13}
    return result


def aggregate(rows):
    def q(values, p):
        return round(float(np.percentile(values, p)), 1) if values else ""

    waits = [int(r["extra_ms"]) for r in rows if int(r["admitted"])]
    holds = [int(r["hold_ms"]) for r in rows if int(r["joint"])]
    return dict(
        n=len(rows),
        speakers=len({r["speaker"] for r in rows}),
        scored=sum(r["reason"] == "scored" for r in rows),
        **{k: sum(int(r[k]) for r in rows) for k in POLICIES},
        median_wait=q(waits, 50),
        p95_wait=q(waits, 95),
        max_wait=q(waits, 100),
        median_hold=q(holds, 50),
        p95_hold=q(holds, 95),
        avg_wait=round(mean(int(r["extra_ms"]) for r in rows), 2) if rows else "",
    )


def save(path, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("manifest", type=Path)
    ap.add_argument("manual", type=Path)
    ap.add_argument("scores", type=Path)
    ap.add_argument("output", type=Path)
    ap.add_argument(
        "--local-text", action="store_true", help="Write private normalized phrase summaries locally"
    )
    args = ap.parse_args()
    with args.scores.open() as src:
        scored = list(csv.DictReader(src))
    assert len(scored) == 2363 and len({r["uid"] for r in scored}) == 2363
    labels = ontology(args.manual)
    manifest = json.loads(args.manifest.read_text())
    assert manifest["manual"] == MANUAL
    records = {r["uid"]: r for r in manifest["records"]}
    assert set(records) == {r["uid"] for r in scored}
    speakers = {
        name: f"s{i + 1:02d}" for i, name in enumerate(sorted({r["speaker"] for r in records.values()}))
    }
    groups = defaultdict(list)
    phrases = defaultdict(list)
    for category, meaning in labels.items():
        groups["act", str(category) + " " + meaning, "target" if category == 1 else "protected"] = []
    for r in scored:
        m = records[r["uid"]]
        t = m["label"]
        cohort = "target" if t == 1 else "protected"
        r["speaker"] = speakers[m["speaker"]]
        assert t in labels and (m["group"] == "backchannel") == (t == 1)
        if r["joint"] == "1":
            assert all(r[k] == "1" for k in ("admitted", "network", "final_joint", "acoustic", "nasal"))
            assert int(r["end_at"]) - int(r["onset"]) < 1200 and int(r["hold_ms"]) < 1250
        count = len(m["text"].split())
        words = re.findall("[a-z0-9]+(?:'[a-z0-9]+)*", m["text"].casefold().replace("’", "'"))
        lexical = any(w in NEGATIVE or w.endswith("n't") for w in words)
        sets = [
            ("overall", "all"),
            ("act", str(t) + " " + labels[t]),
            ("group", m["group"]),
            ("words", str(count) if count < 4 else "4+"),
            ("speaker", r["speaker"]),
            ("reason", r["reason"]),
            ("prefix", r["prefix_veto"] or "none"),
        ]
        if t in {5, 8, 11, 13}:
            sets.append(("role", "Elicit"))
        if t in {6, 7}:
            sets.append(("role", "Suggest or offer"))
        if lexical:
            sets.append(("lexical", "negation token"))
        if t in {4, 5, 6, 7, 8, 11, 13, 15}:
            sets.append(("role", "Inform or elicit or suggestion or offer or negative"))
        for field, value in sets:
            groups[field, value, cohort].append(r)
        phrases[" ".join(words), cohort].append(r)
    summary = [dict(group=g, value=v, cohort=c, **aggregate(rs)) for (g, v, c), rs in groups.items()]
    args.output.mkdir(exist_ok=True, parents=True)
    save(args.output / "ami_summary.csv", summary)
    if args.local_text:
        profile = [dict(phrase=p, cohort=c, **aggregate(rs)) for (p, c), rs in phrases.items()]
        save(
            args.output / "ami_private_phrases.csv",
            sorted(profile, key=lambda r: (-r["n"], r["cohort"], r["phrase"])),
        )
    for r in summary:
        if r["group"] in ("overall", "role", "lexical", "group", "act", "words"):
            print(r)


if __name__ == "__main__":
    main()
