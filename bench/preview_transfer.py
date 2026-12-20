"""Offline matched-prefix development comparison. See transfer/PROTOCOL.md."""

import argparse
import asyncio
import csv
import io
import json
import os
import sys
import zipfile
from importlib.metadata import version
from pathlib import Path

from bench import preview_selective as gate
from bench import vocabulary_material as renderer
from bench.preview_refresh import FRAME, PACKET, RATE, child_env, digest, ms, sha, words

base = gate.baseline
ROOT = Path(__file__).resolve().parents[1]
PRIVATE = Path(".local/work")
ITEMS = PRIVATE / "hr-split-14/items.json"
ITEMS_SHA = "f3e343ab5fceedaca36393e9c21af7875bbce2c96bd40fad98817e6ffd19b8ad"
SELECTIVE_SHA = "b6aae50a61ec31cfae827dfd87a38218473cb964770afe5e2c51e4d71c05d9c2"
VOICES, GAP, WPM = ("Karen", "Rishi"), 320, 158
KINDS = ("dependent", "separate")
GROUPS = ("declarative",) * 6 + ("indirect",) * 3 + ("direct",) * 3
PARTS = ("prefix", *KINDS)
# The second half repeats each prefix with the opposite suffix. Reverse all 24 together.
CASES = [(i, KINDS[(i + half) % 2]) for half in range(2) for i in range(len(GROUPS))]
METRICS = (
    "matched",
    "early",
    "by120",
    "received_by120",
    "final_exact",
    "identity_match",
    "lost",
    "reset",
    "shared_segment",
    "left_exact",
    "prefix_decided",
    "prefix_extended",
)
RISKS = ("both_clean", "mixed", "mixed_final", "intrusion", "intrusion_final", "full_join")
METHODS = (
    *base.METHODS,
    *gate.EXTRA,
    Path("bench/vocabulary_material.py"),
    Path("workers/vocabulary.py"),
)
ADDITIONS = (
    "bench/preview_transfer.py",
    "tests/test_preview_transfer.py",
    "results/engineering/preview/transfer/PROTOCOL.md",
)


def items():
    raw = ITEMS.read_bytes()
    if ITEMS.is_symlink() or digest(raw) != ITEMS_SHA:
        raise ValueError("Changed transfer items")
    rows = json.loads(raw)
    if len(rows) != len(GROUPS) or any(set(r) != set(PARTS) for r in rows):
        raise ValueError("Expected twelve triples")
    for row in rows:
        for kind in KINDS:
            a, b = words(row["prefix"]), words(row[kind])
            base.exclusive_pairs(a, b)
            base.exclusive_pairs(b, a)
    return rows


def driver():
    if sha(Path("bench/preview_selective.py")) != SELECTIVE_SHA:
        raise ValueError("Changed selective reader")
    replay = gate.driver()  # isolated boundary scheduler, original worker command and validation
    replay.CASES = [(3 * i + 1, 3 * i + 1 + PARTS.index(kind), GAP) for i, kind in CASES]
    return replay


def archive():
    """Stable ZIP bytes across checkouts. Never bundle audio, logs or executables."""
    paths = {str(p): p for p in METHODS}
    paths.update({name: ROOT / name for name in ADDITIONS})
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as bundle:
        for name, path in sorted(paths.items()):
            if path.is_symlink():
                raise ValueError(f"Symlinked source {name}")
            bundle.writestr(zipfile.ZipInfo(name), path.read_bytes())
    return output.getvalue()


def recipe(replay):
    return dict(
        methods_sha256=digest(archive()),
        items_sha256=ITEMS_SHA,
        voices=list(VOICES),
        wpm=WPM,
        gap_ms=GAP,
        frame=FRAME,
        packet=PACKET,
        rate=RATE,
        model="v2-retry",
        threads=3,
        schedule=replay.schedule(),
        commands=[replay.command(arm) for arm in gate.ARMS],
        child_env=child_env(),
    )


def sources(rows):
    for source, voice in enumerate(VOICES, 1):
        for i, row in enumerate(rows, 1):
            for part in PARTS:
                yield source, voice, f"{source}-{i:02}-{part}.wav", row[part]


def payload(replay, clips, labels, order):
    pcm, spans = replay.payload(clips, labels, order)
    common = {}
    for span in spans:
        i, kind = CASES[span["case"]]
        # B's preserved pre-roll may contain quiet samples. End the causal audit
        # a full frame before B's first active bin, even on shorter pre-roll.
        cut = span["b_on"] - FRAME
        prefix = pcm[2 * span["start"] : 2 * cut]
        if span["signal_gap_ms"] != GAP or common.setdefault(i, prefix) != prefix:
            raise ValueError("Mismatched prefix or energy gap")
        span.update(
            item=i + 1,
            group=GROUPS[i],
            kind=kind,
            common_end=cut,
            common_sha256=digest(prefix),
            gap_sha256=digest(pcm[2 * span["a_end"] : 2 * span["b_on"]]),
        )
    return pcm, spans


def assemble(dest, replay):
    """Rebuild every stream from the frozen, private WAV files without running a worker."""
    gate.verify_pins()
    files = [base.MODEL / w for w in base.WEIGHTS] + [Path("/usr/bin/say"), gate.BINARY]
    if any(p.is_symlink() for p in files):
        raise ValueError("Symlinked dependency")
    plan = recipe(replay)
    plan.update(
        hashes={str(p.relative_to(Path.cwd()) if p == gate.BINARY else p): sha(p) for p in files},
        python=sys.version,
        numpy=version("numpy"),
        clips={},
        blocks=[],
    )
    clips, labels, streams = {}, {}, {}
    for source, _, name, text in sources(items()):
        path = dest / "audio" / name
        if path.is_symlink():
            raise ValueError("Symlinked input")
        raw = renderer.inspect_pcm(path)
        pcm = raw + bytes(-len(raw) % 256)  # complete the last 8 ms bin
        onset, end = base.activity(pcm)
        clips.setdefault(source, []).append(pcm)
        labels.setdefault(source, []).append(dict(text=text, end_ms=end / 16))
        plan["clips"][name] = dict(wav_sha256=sha(path), pcm_sha256=digest(pcm), onset=onset, end=end)
    for spec in plan["schedule"]:
        source = spec["source"]
        key = source, spec["direction"]
        if key not in streams:
            streams[key] = payload(replay, clips[source], labels[source], spec["order"])
        pcm, spans = streams[key]
        plan["blocks"].append(dict(spec, spans=spans, pcm_sha256=digest(pcm)))
    return plan, streams, labels


def decisions(record):
    spans = {s["case"]: s for s in record["spans"]}
    for d, raw in zip(gate.decision_rows([record]), record.get("decisions", ()), strict=True):
        s = spans[d["case"]]
        sample, cut, t = d["sample"], s["common_end"], raw["decided_ns"] - record["origin_ns"]
        before = t < base.stamp(record["sent_ns"], cut + 1)
        extended = d["reason"] == "extend"
        job = raw["job"]
        yield dict(
            **d,
            item=s["item"],
            kind=s["kind"],
            group=s["group"],
            offset_ms=(sample - s["a_end"]) / 16,
            before_suffix_sent=before,
            prefix_only=s["a_end"] <= sample <= cut and before,
            extension_ms=(d["stop"] - sample) / 16,
            extension_wall_ms=ms(base.stamp(record["read_ns"], d["stop"], FRAME) - t) if extended else 0,
            stale_extension=extended and d["sender_age_ms"] > gate.MAX_AGE,
            missing_tags=bool(job and gate.eligible(job["text"]) and not job["tags"]),
        )


def score(record, span, labels, choices):
    # Preserve the boundary study's raw A/B diagnostics. Only the dependent
    # target changes, and it must appear in a SINGLE fresh post-onset update.
    row = base.score(record, span, labels)
    final = row.pop("final")
    a, b = (labels[span[k] - 1]["text"] for k in ("left", "right"))
    anchors = {w for w in words(a) if len(w) >= 4 and w not in words(b)}
    row.update(
        suffix_matched=row["matched"],
        suffix_final_exact=row["final_exact"],
        intrusion=any(
            anchors.intersection(words(e["text"]))
            for e in record["events"]
            if e["kind"] == "partial" and not e["dropped"] and span["b_on"] < e["sample"] <= span["stop"]
        ),
        intrusion_final=bool(anchors.intersection(words(final))),
    )
    if span["kind"] == "dependent":
        joint = base.score(record, dict(span, left=0, right=1), [dict(text=f"{a} {b}")])
        for key in (
            "matched",
            "final_exact",
            "identity_match",
            "first_ms",
            "first_received_ms",
            "first_sent_ms",
            "first_sample_ms",
            "early",
            "by120",
            "received_by120",
            "lost",
        ):
            row[key] = joint[key]
        if row["matched"] != row["full_join"]:
            raise ValueError("Inconsistent full-request score")
    local = [d for d in choices if d["case"] == span["case"]]
    row.update(
        voice=VOICES[record["source"] - 1],
        prefix_decided=any(d["prefix_only"] for d in local),
        prefix_extended=any(d["prefix_only"] and d["reason"] == "extend" for d in local),
        extensions=sum(d["reason"] == "extend" for d in local),
        extension_ms=sum(d["extension_ms"] for d in local),
    )
    return row


def paired(replay, cases):
    pairs = replay.paired(cases)
    index = {(c["source"], c["direction"], c["case"], c["arm"]): c for c in cases}
    for r in pairs:
        i, kind = CASES[r["case"]]
        r.update(item=i + 1, kind=kind, group=GROUPS[i], voice=VOICES[r["source"] - 1])
        for arm in gate.ARMS:
            c = index[r["source"], r["direction"], r["case"], arm]
            if (c["item"], c["kind"], c["group"]) != (i + 1, kind, GROUPS[i]):
                raise ValueError("Changed case label")
            for key in (*METRICS, *RISKS, "extensions", "extension_ms"):
                r[f"{key}_{arm}"] = c[key]
            r["gap_sha256"] = c["gap_sha256"]
    return pairs


def summary(pairs):
    for kind in KINDS:
        for group in ("all", *dict.fromkeys(GROUPS)):
            rows = [p for p in pairs if p["kind"] == kind and group in ("all", p["group"])]
            for metric in METRICS + (RISKS if kind == "separate" else ()):
                a, b = (f"{metric}_{arm}" for arm in gate.ARMS)
                added = [r["item"] for r in rows if not r[a] and r[b]]
                removed = [r["item"] for r in rows if r[a] and not r[b]]
                yield dict(
                    kind=kind,
                    group=group,
                    metric=metric,
                    pairs=len(rows),
                    scripts=len({r["item"] for r in rows}),
                    n176=sum(r[a] for r in rows),
                    n_selective=sum(r[b] for r in rows),
                    added=len(added),
                    removed=len(removed),
                    both=sum(r[a] and r[b] for r in rows),
                    neither=sum(not r[a] and not r[b] for r in rows),
                    scripts_added=len(set(added)),
                    scripts_removed=len(set(removed)),
                )


def contrasts(pairs):
    index = {(p["source"], p["direction"], p["item"], p["kind"]): p for p in pairs}
    for source, voice in enumerate(VOICES, 1):
        for direction in (1, -1):
            for item, group in enumerate(GROUPS, 1):
                a, b = (index[source, direction, item, k] for k in KINDS)
                row = dict(
                    voice=voice,
                    direction=direction,
                    item=item,
                    group=group,
                    identical_gap_pcm=a["gap_sha256"] == b["gap_sha256"],
                )
                for r, fields in ((a, ("by120", "final_exact")), (b, ("by120", "final_exact", *RISKS))):
                    for metric in fields:
                        x, y = (r[f"{metric}_{arm}"] for arm in gate.ARMS)
                        row[f"{r['kind']}_{metric}_delta"] = int(y) - int(x)
                    for key in ("prefix_decided", "prefix_extended"):
                        row[f"{r['kind']}_{key}"] = r[f"{key}_selective"]
                yield row


def tables(replay, records, plan, labels):
    blocks, cases, choices = [], [], []
    for record, block, spec in zip(records, plan["blocks"], replay.schedule(), strict=True):
        if (
            any(block[k] != v for k, v in spec.items())
            or any(record[k] != v for k, v in block.items())
            or [s["case"] for s in block["spans"]] != spec["order"]
            or record["ready"] != records[0]["ready"]
            or set(record["ready"]) != {"recognize", "python", "vad", "vad_weights", "versions"}
            or record["ready"]["recognize"] != gate.PIN
        ):
            raise ValueError("Changed labels, playback order or execution environment")
        replay.validate(record, block["pcm_sha256"], block["spans"][-1]["stop"])
        current = list(decisions(record))
        choices.extend(current)
        diag = replay.diagnostics(record)
        blocks.append(
            dict(
                **diag,
                voice=VOICES[record["source"] - 1],
                extensions=sum(d["reason"] == "extend" for d in current),
                resumed=sum(d["outcome"] == "resumed" for d in current),
                expired=sum(d["outcome"] == "expired" for d in current),
                pending=sum(d["reason"] == "pending" for d in current),
                missing_tags=sum(d["missing_tags"] for d in current),
                extension_ms=sum(d["extension_ms"] for d in current),
                extension_wall_ms=round(sum(d["extension_wall_ms"] for d in current), 3),
                stale_extensions=sum(d["stale_extension"] for d in current),
                timing_flag=bool(
                    diag["drops"]
                    or any(t - i * 20_000_000 >= 20_000_000 for i, t in enumerate(record["sent_ns"], 1))
                ),
            )
        )
        for s in record["spans"]:
            bounds = [k for k, n, _ in record["segments"] if s["start"] < n <= s["stop"]]
            if bounds and (bounds[0] != "start" or bounds[-1] != "end"):
                raise ValueError("Unisolated case")
            cases.append(score(record, s, labels[record["source"]], current))
    pairs = paired(replay, cases)
    return dict(
        blocks=blocks,
        cases=cases,
        paired=pairs,
        summary=list(summary(pairs)),
        contrasts=list(contrasts(pairs)),
        decisions=choices,
    )


def csv_bytes(rows):
    # A silent replay has no decisions. Still publish a valid header.
    fields = (
        list(rows[0])
        if rows
        else (
            "block source direction case gap segment sample quiet_ms snapshot sender_age_ms tail "
            "ready_margin_ms reason outcome stop stop_quiet item kind group offset_ms before_suffix_sent "
            "prefix_only extension_ms extension_wall_ms stale_extension missing_tags"
        ).split()
    )
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def encoded(value):
    return (json.dumps(value, sort_keys=True, allow_nan=False, indent=2) + "\n").encode()


def frozen(path, data, *, write):
    if write:
        with path.open("xb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        path.chmod(0o400)
    if path.is_symlink() or path.read_bytes() != data:
        raise ValueError(f"Changed artifact {path.name}")


def lock(dest, replay, *, prepare=False, expected=None):
    public = dest / "public"
    if prepare:
        rows = items()
        original = recipe(replay)
        dest.mkdir(mode=0o700)
        public.mkdir()
        audio = dest / "audio"
        audio.mkdir()
        for _, voice, name, text in sources(rows):
            renderer.render(audio / name, dict(voice=voice, sentence=text), WPM, audio)
        if recipe(replay) != original:
            raise ValueError("Changed method during rendering")
    if any(p.is_symlink() for p in (dest, public, dest / "audio")):
        raise ValueError("Expected private directories")
    plan, streams, labels = assemble(dest, replay)
    archive_bytes = archive()
    if digest(archive_bytes) != plan["methods_sha256"]:
        raise ValueError("Changed methods")
    sha256 = digest(encoded(plan))
    if expected is not None and sha256 != expected:
        raise ValueError("Plan differs from the supplied commitment")
    frozen(public / "methods.zip", archive_bytes, write=prepare)
    frozen(public / "plan.json", encoded(plan), write=prepare)
    frozen(public / "plan.sha256", f"{sha256}  plan.json\n".encode(), write=prepare)
    print("plan", sha256, flush=True)
    return plan, streams, labels


async def collect(dest, replay, plan, streams):
    path = dest / "observed.jsonl"
    with path.open("x") as out, (dest / "worker.log").open("x") as log:
        for block in plan["blocks"]:
            pcm, _ = streams[block["source"], block["direction"]]
            observed = await replay.collect(pcm, block["arm"], log)
            record = {**block, **observed}
            print(json.dumps(record, allow_nan=False, separators=(",", ":")), file=out, flush=True)
            replay.validate(record, block["pcm_sha256"], len(pcm) // 2)
            print(replay.diagnostics(record), flush=True)
    path.chmod(0o400)
    frozen(dest / "observed.sha256", (sha(path) + "\n").encode(), write=True)


def report(dest, replay, plan, labels, *, write):
    raw = (dest / "observed.jsonl").read_bytes()
    frozen(dest / "observed.sha256", (digest(raw) + "\n").encode(), write=False)
    records = [json.loads(line) for line in raw.splitlines()]
    output = tables(replay, records, plan, labels)
    for name, rows in output.items():
        frozen(dest / "public" / f"{name}.csv", csv_bytes(rows), write=write)
    frozen(dest / "public/runtime.json", encoded(records[0]["ready"]), write=write)
    print("verified", {k: len(v) for k, v in output.items()}, flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("dest", type=Path, nargs="?")
    modes = cli.add_mutually_exclusive_group()
    for mode in ("check", "prepare", "play", "verify"):
        modes.add_argument("--" + mode, action="store_true")
    cli.add_argument("--plan-sha256", help="Compare with the independently recorded plan digest")
    args = cli.parse_args()
    replay = driver()
    if args.check:
        if args.dest or args.plan_sha256:
            cli.error("--check takes no path or plan digest")
        print(
            "items",
            len(items()),
            "blocks",
            len(replay.schedule()),
            "recipe",
            digest(encoded(recipe(replay))),
        )
        return
    if not args.dest or args.dest.absolute().parent != PRIVATE.absolute() or args.dest.is_symlink():
        cli.error("Use a direct child of .local/work")
    if args.play and not args.plan_sha256:
        cli.error("--play needs the plan digest printed by --prepare")
    dest = args.dest
    plan, streams, labels = lock(
        dest, replay, prepare=not (args.verify or args.play), expected=args.plan_sha256
    )
    if args.prepare:
        return
    if not args.verify:
        asyncio.run(collect(dest, replay, plan, streams))
        del streams
        plan, _, labels = lock(dest, replay, expected=digest(encoded(plan)))
    report(dest, replay, plan, labels, write=not args.verify)


if __name__ == "__main__":
    os.umask(0o077)
    sys.addaudithook(base.forbid_network)
    main()
