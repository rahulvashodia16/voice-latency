"""Verify and export the two no-provider microphone tests. No browser or audio playback."""

import argparse
import csv
import json
import math
import os
import zipfile
from pathlib import Path

import soundfile as sf

from bench import device, mic_integrity, mic_speech
from bench.mic_delivery_audit import compare as matching
from bench.trial import durable, sha


def verify(plan_name, path, seal, receipt):
    if sha(path / "plan.json") != seal or sha(path / "trials.jsonl") != receipt:
        raise ValueError("Unexpected plan or observation")
    plan = json.loads((path / "plan.json").read_text())
    if tuple(plan["order"]) != mic_integrity.SCHEDULE:
        raise ValueError("Unrecognized order")
    if plan_name == "neutral":
        pinned = {
            "bench/mic_integrity.py": plan["driver"],
            "bench/duplex_bridge.py": plan["bridge"],
            "client/dist/duplex.js": plan["recorder"],
        }
        files = plan["files"]
        templates = mic_integrity.probes()
    else:
        pinned = plan["files"]
        files = plan["programs"]
        _, clips = device.read_inputs(mic_speech.PANEL, mic_integrity.RATE)
        templates = list(map(mic_speech.quantize, clips[: len(mic_integrity.SCHEDULE)]))
    if any(sha(Path(k)) != v for k, v in pinned.items()) or any(
        sha(path / k) != v for k, v in files.items()
    ):
        raise ValueError("Changed microphone test dependencies")
    records = [json.loads(t) for t in (path / "trials.jsonl").read_text().splitlines()]
    rows = []
    for n, (label, r) in enumerate(zip(mic_integrity.SCHEDULE, records, strict=True), 1):
        indices = [1, 2] if plan_name == "neutral" else [(n - 1) // 2 * 2 + i for i in (1, 2)]
        if r["n"] != n or r["condition"] != label or r.get("indices", indices) != indices:
            raise ValueError("Wrong schedule")
        record = path / f"record-{n}.flac"
        digest = r.get("sha", r.get("partial"))
        if digest and sha(record) != digest:
            raise ValueError("Changed browser recording")
        if "results" in r:
            x, sr = sf.read(record, dtype="int16")
            if sr != mic_integrity.RATE or x.ndim != 2 or x.shape[1] != 2:
                raise ValueError("Changed recording format")
            if len(r["results"]) != 2 or len(r["offsets"]) != 2:
                raise ValueError("Missing result")
        for i, clip in enumerate(indices):
            output = dict(
                panel=plan_name,
                call=n,
                source=clip,
                position=i + 1,
                condition=label,
                error=r.get("error"),
                recording=digest,
                wrong=None,
                correlation=None,
                aligned=None,
                clock_gaps=None,
                packet_delta=None,
                run_check=None,
                extra=None,
                unmatched=None,
                intact=False,
            )
            if "results" in r:
                ref = templates[clip - 1]
                row = r["results"][i]
                position = r["offsets"][i]
                # JSON stores half-open span tuples as two-element arrays.
                rec = json.loads(json.dumps(mic_integrity.compare(x[:, 0], ref, position)))
                if any(
                    row[k] != v and not (k == "correlation" and math.isclose(row[k], v, abs_tol=1e-9))
                    for k, v in rec.items()
                ):
                    raise ValueError("Changed offset or count")
                left = max(0, position - sr // 5)
                right = min(len(x), position + len(ref) + sr // 2)
                runs = matching(ref, x[left:right, 0], row.get("reference_start", rec["start"]) - left)
                if row.get("checked", runs) != runs:
                    raise ValueError("Changed run diagnostic")
                gaps = len(r["network"]["gaps"])
                delta = r["network"]["bridge"]["packet_delta"]
                output.update(
                    wrong=rec["wrong"],
                    correlation=rec["correlation"],
                    aligned=row.get("aligned"),
                    clock_gaps=gaps,
                    packet_delta=delta,
                    run_check=runs["diagnostic"],
                    extra=runs.get("extra_frames_between_matches"),
                    unmatched=runs.get("unmatched_frames"),
                    intact=not (gaps or delta or rec["wrong"]) and not r.get("error"),
                )
            rows.append(output)
    return rows, pinned


def export(neutral, speech, out, seals):
    rows = []
    files = set()
    metadata = {}
    for i, (name, path) in enumerate([("neutral", neutral), ("speech", speech)]):
        seal, receipt = seals[2 * i : 2 * i + 2]
        values, deps = verify(name, path, seal, receipt)
        rows.extend(values)
        files.update(deps)
        metadata[name] = dict(plan=seal, observations=receipt)
    if any(
        (neutral / file).read_bytes() != (speech / file).read_bytes()
        for file in ("before.js", "after.js")
    ):
        raise ValueError("Not the same intervention")
    out.mkdir(parents=True, exist_ok=False)
    for name, path in (("neutral", neutral), ("speech", speech)):
        (out / (name + ".json")).write_bytes((path / "plan.json").read_bytes())
    with (out / "probes.csv").open("x", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    files.update(
        [
            "bench/mic_proof.py",
            "bench/mic_history.py",
            "bench/duplex_smoke.py",
            "bench/duplex_voice.py",
            "bench/trial.py",
            "bench/scoring.py",
            "tests/test_mic_delivery_audit.py",
        ]
    )
    with zipfile.ZipFile(out / "methods.zip", "x") as z:
        for key in sorted(files):
            if Path(key).suffix in {".py", ".js", ".md"}:
                z.writestr(zipfile.ZipInfo(key), Path(key).read_bytes(), zipfile.ZIP_DEFLATED)
        for expr in ("before.js", "after.js"):
            z.writestr(zipfile.ZipInfo("programs/" + expr), (neutral / expr).read_bytes())
    with (out / "receipts.json").open("x") as f:
        durable(
            f,
            dict(
                seals=metadata,
                files={p.name: sha(p) for p in out.glob("*") if p.name != "receipts.json"},
            ),
        )


if __name__ == "__main__":
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    for field in ("neutral", "speech", "out"):
        cli.add_argument(field, type=Path)
    cli.add_argument("seals", nargs=4)
    export(**vars(cli.parse_args()))
