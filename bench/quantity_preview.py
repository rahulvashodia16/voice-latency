"""Compare private decoder opportunities with the actual primary wording.

Offline only. These are independent playbacks with different leading silence,
network conditions and host loads. A matching key is necessary for draft reuse
but cannot grant a release. No references or endpoint labels enter a worker.
"""

import argparse
import io
import json
import sys
import tempfile
import zipfile
from pathlib import Path

from bench import line_report, stream_audit
from bench.development import sheet
from bench.stream_comparison import ARMS, CODECS, SOURCES, detail, offline
from bench.trial import sha
from workers.turn_policy import identity

PRIOR = Path("runs/lines-01")
PUBLISHED = Path("results/engineering/quantities/trials.csv")
CONDITIONS = {"PCM": "wide", "PCMU": "phone"}


def compare(record, reference, final):
    """Check exact prompt identity separately from the looser lexical measure."""
    target = identity(final)
    if not target:
        raise ValueError("Expected a nonempty primary")
    stats = detail(record, reference, previous=final)
    last = None
    for e in record["events"]:
        if e["sample"] < 0:
            continue
        if e["event"] == "start" or identity(e["content"]) != target:
            last = None
        elif last is None:
            last = round(e["at_ms"] - record["end_ms"], 2)
    if not record["enabled"]:
        last = None
    before = last is not None and last < 0
    return dict(
        lexical_before=stats["stable_end"],
        lexical_final=stats["final_exact"],
        worker_ever_before=stats["primary_early"],
        worker_before=before,
        worker_120=last is not None and last < 120,
        worker_final=last is not None,
        stable_both=before and stats["stable_end"],
        wording_different=stats["stable_end"] and not before,
        matched_wrong_words=before and not stats["stable_end"],
    )


def prior(temp):
    source = SOURCES["numbers"].parent
    rows = list(line_report.read(source, PRIOR))
    table = temp / "verified.csv"
    sheet(table, rows)
    if table.read_bytes() != PUBLISHED.read_bytes():
        raise ValueError("Different earlier recognitions")
    found = {}
    for r in rows:
        if r["region"] != "in" or r["kind"] not in CONDITIONS.values():
            continue
        key = r["source_sha256"], r["kind"]
        if (
            key in found or r["failed"] or r["split"] or r["missing"]
            or r["model"] != "flux-general-en-v1.0"
        ):
            raise ValueError("Need one primary final per signal")
        found[key] = r
    return found


def pairs(rows):
    for mode in ARMS:
        if mode == "v2-retry":
            continue
        for metric in (
            "lexical_before", "worker_ever_before", "worker_before", "worker_120",
            "worker_final", "stable_both", "matched_wrong_words",
        ):
            def selected(name, field=metric):
                table = {}
                for row in rows:
                    if row["mode"] != name:
                        continue
                    key = row["index"], row["order"]
                    if key in table:
                        raise ValueError("Duplicate local reading")
                    table[key] = row[field]
                return table

            base, new = selected("v2-retry"), selected(mode)
            if not base or base.keys() != new.keys():
                raise ValueError("Unmatched local readings")
            yield dict(
                mode=mode, metric=metric, n=len(base),
                baseline=sum(base.values()), comparison=sum(new.values()),
                gained=sum(new[k] and not base[k] for k in base),
                lost=sum(base[k] and not new[k] for k in base),
            )


def make(dest, manifest):
    evidence = json.loads(manifest.read_bytes())
    groups = {g["codec"]: g for g in evidence["groups"] if g["source"] == "numbers"}
    if not groups:
        raise ValueError("No audited quantity runs available")
    turns = json.loads(SOURCES["numbers"].read_bytes())["turns"]
    if len(turns) != 48:
        raise ValueError("Unexpected corpus")
    total, paired, records = [], [], []
    with tempfile.TemporaryDirectory() as name:
        flux = prior(Path(name))
    if len(flux) != len(CODECS) * len(turns):
        raise ValueError("Expected regional recognition on each original waveform")
    for codec, group in groups.items():
        folder = Path(f"runs/stream-numbers-{codec}-01")
        if (
            group["attempts"] != 2 * len(ARMS) * len(turns)
            or any(sha(folder / p) != group["sha256"][p] for p in stream_audit.STAGES)
        ):
            raise ValueError("Different local evidence")
        results = []
        for record in stream_audit.lines(folder / "observed.jsonl"):
            index = record["id"]
            t = turns[index - 1]
            heard = flux[t["sha256"], CONDITIONS[codec]]
            if t["text"] != heard["reference"] or t["file"] != heard["file"]:
                raise ValueError("Different source")
            scores = compare(record, t["text"], heard["heard"])
            if scores["worker_before"] and scores["lexical_before"] != heard["exact"]:
                raise ValueError("Contradictory scoring")
            results.append(dict(
                codec=codec, mode=record["mode"], order=stream_audit.direction(record["block"]),
                index=index, family=heard["family"], primary_exact=heard["exact"], **scores,
            ))
        if len(results) != group["attempts"]:
            raise ValueError("Incomplete local condition")
        records.extend(results)
        for treatment in ARMS:
            for family in ["all", *sorted({r["family"] for r in results})]:
                subset = [
                    x for x in results
                    if x["mode"] == treatment and family in ("all", x["family"])
                ]
                total.append(dict(
                    codec=codec, mode=treatment, family=family, n=len(subset),
                    **{k: sum(row[k] for row in subset) for k in ("primary_exact", *scores)},
                ))
        paired.extend(dict(codec=codec, **row) for row in pairs(results))
    dest.mkdir(exist_ok=False, parents=True)
    sheet(dest / "detail.csv", records)
    sheet(dest / "paired.csv", paired)
    sheet(dest / "summary.csv", total)
    include = (
        "bench/quantity_preview.py", "tests/test_quantity_preview.py", "bench/line_recognition.py",
        "bench/line_report.py", "bench/context_probe.py",
    )
    buff = io.BytesIO()
    with zipfile.ZipFile(buff, "w") as z:
        for p in include:
            z.writestr(zipfile.ZipInfo(p), Path(p).read_bytes(), zipfile.ZIP_DEFLATED)
    (dest / "method.zip").write_bytes(buff.getvalue())
    plan = json.loads((PRIOR / "plan.json").read_bytes())
    hashes = dict(
        earlier_plan=sha(PRIOR / "plan.json"), earlier_driver=plan["driver"],
        driver_now=sha(Path("bench/line_recognition.py")),
        earlier_socket=plan["stream"], socket_now=sha(Path("bench/context_probe.py")),
        earlier_records=sha(PRIOR / "records.jsonl"), published_trials=sha(PUBLISHED),
        local_evidence=sha(manifest), outputs={p.name: sha(p) for p in sorted(dest.iterdir())},
    )
    (dest / "sources.json").write_text(json.dumps(hashes, indent=2) + "\n")


if __name__ == "__main__":
    sys.addaudithook(offline)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("dest", type=Path)
    cli.add_argument("manifest", type=Path)
    make(**vars(cli.parse_args()))
