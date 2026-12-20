"""Revalidate complete offline stream groups and export transcript-free tables.

Run from the repository root. Omit RUN to require all ten groups. Repeat the
same invocation with --check to compare a publication to the private evidence.
"""

import argparse
import json
import math
import sys
import tempfile
import zipfile
from pathlib import Path
from statistics import median

from bench import stream_comparison as replay
from bench.preview_refresh import FRAME, LEAD, PACKET
from bench.trial import sha

COUNTS = dict(public=31, voice1=10, voice2=10, names=12, numbers=48)
RUNS = {
    Path(f"runs/stream-{source}-{codec}-01"): (source, codec)
    for source in COUNTS
    for codec in replay.CODECS
}
STAGES = (
    "source.zip",
    "plan.json",
    "observed.jsonl",
    "runtime.jsonl",
    "observations.csv",
    "summary.csv",
    "paired.csv",
    "blocks.csv",
)
PUBLIC = ("summary.csv", "paired.csv", "blocks.csv")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def finite(x):
    return type(x) in (int, float) and math.isfinite(x)


def lines(path):
    return [json.loads(s) for s in path.read_text().splitlines()]


def hashes(paths):
    return {str(p): sha(p) for p in paths}


def fingerprint(value):
    return replay.digest(json.dumps(value, sort_keys=True, allow_nan=False).encode())


def inputs(folder, source, codec, deps, stages):
    """Rebuild the plan from trusted paths, never paths supplied by a trial."""
    with zipfile.ZipFile(folder / "source.zip") as bundle:
        require(bundle.namelist() == list(map(str, replay.FILES)), "Unexpected source files")
        for name in bundle.namelist():
            require(replay.digest(bundle.read(name)) == deps[name], "Source snapshot differs")
    manifest = replay.SOURCES[source]
    scenario, clips = replay.read_inputs(manifest, 16000)
    turns = scenario["turns"]
    require(len(turns) == len(clips) == COUNTS[source], "Changed corpus size")
    files = [manifest.parent / t["file"] for t in turns]
    audio_hashes = hashes(files)
    originals = []
    for t, path in zip(turns, files, strict=True):
        digest = audio_hashes[str(path)]
        require(replay.spelling(t["text"]) and t.get("sha256", digest) == digest, "Changed reference")
        originals.append(dict(file=t["file"], sha256=digest))
    previous = [None] * len(turns)
    logs = replay.LOGS if (source, codec) == ("public", "PCM") else ()
    if logs:
        previous = replay.regional((r for path in logs for r in lines(path)), originals)
    audio = replay.signals(clips, codec)
    order = replay.schedule(source, codec, len(turns))
    expected = dict(
        source=source,
        codec=codec,
        stream=[replay.digest(raw) for raw, _ in audio],
        source_digest=stages["source.zip"],
        hashes=deps | audio_hashes | hashes([manifest, *logs]),
        blocks=order,
        decoders=replay.DECODERS,
    )
    plan = json.loads((folder / "plan.json").read_text())
    require(fingerprint(plan) == fingerprint(expected), "Changed plan, input, decoder or schedule")
    return turns, previous, audio, order


def validate_record(r, item, end_ms, sent_through):
    raw, samples = item
    require(
        type(r["samples"]) is int
        and r["samples"] == samples
        and finite(r["end_ms"])
        and r["end_ms"] == end_ms,
        "Changed audio or timing mark",
    )
    require(
        type(r["enabled"]) is bool and all(finite(r[k]) and r[k] >= 0 for k in ("slip_ms", "load")),
        "Invalid recording health",
    )
    # A retained frame may precede its start. Only receipts and sent PCM
    # must be monotonic. replay.detail checks both sample age limits.
    # A delayed event from the previous clip can arrive during this lead-in.
    # The scorer ignores pre-origin samples. The block clock still has to fit.
    origin = sent_through - len(raw) // 2 + LEAD
    last_at, last_sent = -500, -LEAD
    for e in r["events"]:
        sent, sample, at = e["sent_samples"], e["sample"], e["at_ms"]
        require(
            type(sent) is int
            and type(sample) is int
            and finite(at)
            and last_sent <= sent <= len(raw) // 2 - LEAD
            and not (sent + LEAD) % PACKET
            and sample + origin > 0
            and not (sample + origin) % FRAME,
            "Invalid packet or VAD clock",
        )
        # A packet was sent at or after its deadline. The next packet
        # cannot arrive later than its deadline plus the worst recorded slip.
        require(
            last_at <= at and sent / 16 - 0.01 <= at <= sent / 16 + 20 + r["slip_ms"] + 0.011,
            "Invalid receipt time",
        )
        kind = e["event"]
        require(
            kind in ("start", "partial")
            and isinstance(e["content"], str)
            and (e["content"] == "" if kind == "start" else e["content"].strip()),
            "Invalid preview",
        )
        last_at, last_sent = at, sent
    for d in r["diagnostics"]:
        kind = d["event"]
        if kind == "preview_dropped":
            require(
                d["reason"] == "lag" and finite(d["lag_ms"]) and d["lag_ms"] > 160,
                "Invalid dropped preview",
            )
        elif kind == "preview_redecode":
            require(
                r["mode"] in ("v2-retry", "v2-long")
                and type(d["recovered"]) is bool
                and type(d["sample"]) is int
                and 0 < d["sample"] <= sent_through
                and not d["sample"] % FRAME,
                "Invalid retry",
            )
        else:
            require(kind == "preview_disconnected" and not r["enabled"], "Invalid disconnect")


def health(records):
    starts = [sum(e["event"] == "start" for e in r["events"]) for r in records]
    return dict(
        no_start=starts.count(0),
        split=sum(n > 1 for n in starts),
        no_text=sum(not any(e["content"] and e["sample"] >= 0 for e in r["events"]) for r in records),
        recovered=sum(
            d["event"] == "preview_redecode" and d["recovered"]
            for r in records
            for d in r["diagnostics"]
        ),
    )


def validate_block(block, spec, records, duration):
    expected = dict(
        block=spec["block"],
        mode=spec["mode"],
        disabled=sum(not r["enabled"] for r in records),
        load=median(r["load"] for r in records),
        max_slip_ms=max(r["slip_ms"] for r in records),
    )
    times = ("startup_ms", "cpu_s", "wall_s")
    require(
        block.keys() == expected.keys() | set(times)
        and expected.items() <= block.items()
        and all(finite(block[k]) and block[k] >= 0 for k in times)
        and block["wall_s"] + 0.006 >= duration + block["startup_ms"] / 1000,
        "Inconsistent runtime log",
    )
    enabled = True
    for r in records:
        disconnects = sum(d["event"] == "preview_disconnected" for d in r["diagnostics"])
        require(enabled - r["enabled"] == disconnects, "Inconsistent decoder state")
        enabled = r["enabled"]


def direction(block):
    return "forward" if block <= len(replay.ARMS) else "reverse"


def split_pair(p, groups):
    def hits(mode):
        return {r["clip"] for r in groups[mode] if r[p["metric"]]}

    old, new = hits(p["control"]), hits(p["mode"])
    n = len(groups[p["mode"]])
    return dict(
        p,
        n=n,
        old=len(old),
        new=len(new),
        wins=len(new - old),
        losses=len(old - new),
        both=len(old & new),
        neither=n - len(old | new),
        won_both_directions=None,
        lost_both_directions=None,
    )


def hit_time(group, key):
    times = [r[key] for r in group if r[key] is not None]
    return round(median(times), 2) if times else None


def aggregate(labels, rows, totals, pairs, blocks, output):
    for order in ("forward", "reverse", "all"):
        base = dict(labels, order=order)
        groups = {}
        for total in totals:
            mode = total["mode"]
            selected = [b for b in blocks if b["mode"] == mode and order in ("all", b["order"])]
            numbers = {b["block"] for b in selected}
            group = groups[mode] = [r for r in rows if r["block"] in numbers]
            counts = dict(total)
            if order != "all":
                counts["n"] = len(group)
                for key in counts.keys() - {"mode", "n"}:
                    if counts[key] is not None:
                        counts[key] = sum(r[key] for r in group)
            gap, threads = replay.DECODERS[mode]
            output["summary.csv"].append(
                dict(
                    **base,
                    **counts,
                    reset_ms=gap,
                    threads=threads,
                    first_median_if_exact_ms=hit_time(group, "first"),
                    stable_median_if_final_ms=hit_time(group, "stable"),
                    **{
                        key: sum(b[key] for b in selected)
                        for key in ("disabled", "no_start", "split", "no_text", "recovered")
                    },
                    cpu_s=round(sum(b["cpu_s"] for b in selected), 2),
                    wall_s=round(sum(b["wall_s"] for b in selected), 2),
                    median_load=median(r["load"] for r in group),
                    max_slip_ms=max(r["slip_ms"] for r in group),
                )
            )
        for pair in pairs:
            values = pair if order == "all" else split_pair(pair, groups)
            output["paired.csv"].append(dict(base, **values))


def audit_group(folder, deps, temp, output):
    source, codec = RUNS[folder]
    labels = dict(source=source, codec=codec)
    stages = {name: sha(folder / name) for name in STAGES}
    turns, previous, audio, order = inputs(folder, source, codec, deps, stages)
    observed, runtime = (lines(folder / name) for name in ("observed.jsonl", "runtime.jsonl"))
    n = len(turns)
    require(len(observed) == len(order) * n and len(runtime) == len(order), "Incomplete group")
    rows, blocks = [], []
    duration = sum(len(raw) for raw, _ in audio) / 32000
    for j, (spec, block) in enumerate(zip(order, runtime, strict=True)):
        records = observed[j * n : (j + 1) * n]
        sent_through = 0
        for r, i in zip(records, spec["order"], strict=True):
            require(
                type(r["block"]) is int
                and type(r["id"]) is int
                and (r["block"], r["mode"], r["id"]) == (spec["block"], spec["mode"], i + 1),
                "Changed trial order or decoder",
            )
            sent_through += len(audio[i][0]) // 2
            validate_record(r, audio[i], turns[i]["end_ms"], sent_through)
            rows.append(replay.detail(r, turns[i]["text"], previous[i]))
        validate_block(block, spec, records, duration)
        blocks.append(
            dict(
                **labels,
                order=direction(block["block"]),
                n=n,
                **block,
                **health(records),
                drops=sum(r["drops"] for r in rows[-n:]),
                retries=sum(r["retries"] for r in rows[-n:]),
            )
        )
    totals, pairs = replay.summaries(rows, n)
    for name, table in (
        ("observations.csv", rows),
        ("summary.csv", totals),
        ("paired.csv", pairs),
        ("blocks.csv", runtime),
    ):
        replay.sheet(temp / name, table)
        require(sha(temp / name) == stages[name], f"Changed {name}")
    require(all(sha(folder / name) == h for name, h in stages.items()), "Run changed during audit")
    output["blocks.csv"].extend(blocks)
    aggregate(labels, rows, totals, pairs, blocks, output)
    return dict(labels, recordings=n, attempts=len(rows), sha256=stages)


def audit(dest, runs=(), check=False):
    selected = list(runs or RUNS)
    require(
        len(set(selected)) == len(selected) and set(selected) <= RUNS.keys(),
        "Unknown or duplicate stream group",
    )
    if not check:
        require(not dest.exists(), "Choose a new output directory or use --check")
        dest.parent.mkdir(parents=True, exist_ok=True)
    deps = hashes(replay.dependencies())
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        temp = Path(tmp)
        output = {k: [] for k in PUBLIC}
        groups = [audit_group(p, deps, temp, output) for p in RUNS if p in selected]
        release = temp / "public"
        release.mkdir()
        for name, rows in output.items():
            replay.sheet(release / name, rows)
        manifest = dict(
            groups=groups,
            missing=[dict(source=s, codec=c) for p, (s, c) in RUNS.items() if p not in selected],
            attempts=sum(g["attempts"] for g in groups),
            scheduled=sum(COUNTS.values()) * 2 * len(replay.ARMS) * len(replay.CODECS),
            decoders=replay.DECODERS,
            auditor_sha256=sha(Path(__file__)),
            dependencies_sha256=fingerprint(deps),
            source_sha256={str(p): deps[str(p)] for p in replay.FILES},
            tables_sha256={name: sha(release / name) for name in PUBLIC},
        )
        (release / "provenance.json").write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n")
        if check:
            require(
                {p.name for p in dest.iterdir()} == {*PUBLIC, "provenance.json"},
                "Unexpected public file set",
            )
            for path in release.iterdir():
                require(sha(path) == sha(dest / path.name), f"Published {path.name} differs")
        else:
            release.rename(dest)
        return manifest


if __name__ == "__main__":
    sys.addaudithook(replay.offline)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("runs", type=Path, nargs="*", metavar="RUN")
    parser.add_argument("--check", action="store_true")
    result = audit(**vars(parser.parse_args()))
    print(f"Validated {result['attempts']}/{result['scheduled']} scheduled attempts")
