"""Use the actual return channel for on-device conversation and pause tests."""

import argparse
import csv
import json
import tempfile
from hashlib import sha256
from pathlib import Path

import soundfile as sf

from bench.development import sheet
from bench.device import read_inputs, score
from bench.request_review import RATINGS
from bench.trial import load_plan, sha


def evidence(folder, target):
    plan, events = load_plan(folder)
    settings = plan["settings"]
    if not settings.get("local") or settings["separate"] or settings["sip"]:
        raise ValueError("Expected a local browser conversation")
    if any(e["state"] == "inputs_changed" for e in events):
        raise ValueError("Plan changed")
    matches = [p for p in Path("bench/callers").glob("*/input.json") if sha(p) == plan["manifest"]]
    if len(matches) != 1:
        raise ValueError("Invalid or ambiguous caller manifest")
    source = matches[0]
    for name, digest in plan["samples"].items():
        if sha(source.parent / name) != digest:
            raise ValueError("Changed source")
    for worker, indices in plan["calls"].items():
        path = folder / (worker + ".json")
        trial = [e for e in events if e["label"] == worker]
        recorded = [e for e in trial if e["state"] == "recorded"]
        if len(recorded) > 1:
            raise ValueError("Multiple calls under one label")
        base = dict(
            run=folder.name, corpus=source.parent.name, worker=worker, policy=settings["eagerness"]
        )
        if not recorded:
            for i in indices:
                yield dict(**base, index=i, recorded=False), None
            continue
        entry = recorded[0]
        audio = path.with_suffix(".flac")
        if sha(path) != entry["record_sha256"] or sha(audio) != entry["audio_sha256"]:
            raise ValueError("Changed call")
        data = json.loads(path.read_text())
        variant = data["variant"]
        x, rate = sf.read(audio, dtype="int16")
        manifest, clips = read_inputs(source, rate)
        turns = manifest["turns"]
        if (
            data["worker"] != worker
            or data["eagerness"] != settings["eagerness"]
            or data["rate"] != rate
            or rate != 48000
            or x.ndim != 2
            or x.shape[1] != 2
            or variant["adapter"] != settings["adapter_sha256"]
            or variant["concise"] != settings["concise"]
            or data["notes"].strip() != manifest.get("notes", "").strip()
            or indices != list(range(1, len(turns) + 1))
            or len(data["turns"]) != len(turns)
            or data["events"][0].get("cloud")
            or data.get("incomplete")
        ):
            raise ValueError("Unexpected model, caller, or policy")
        score(x, rate, turns, clips, data["offsets"], data["network"].get("gaps", []))
        single = [e["state"] for e in trial] == ["started", "recorded"]
        audio_hash = entry["audio_sha256"]
        prior = []
        for n, t in enumerate(turns):
            saved = data["turns"][n]
            if not t.items() <= saved.items():
                raise ValueError("Changed timing")
            begin = saved["ns"]
            end = data["turns"][n + 1]["ns"] if n + 1 < len(turns) else float("inf")
            within = [e for e in data["events"] if begin <= e["ns"] < end]
            finals = [e.get("text", "") for e in within if e["event"] == "final"]
            answers = [e for e in within if e["event"] == "answer"]
            uid = sha256(f"{folder.name}|{worker}|{n}".encode()).hexdigest()[:16]
            clip = target / (uid + ".flac")
            if clip.exists():
                raise ValueError("Duplicate ID")
            stop = turns[n + 1]["start"] if n + 1 < len(turns) else len(x)
            sf.write(clip, x[t["start"] : stop, 1], rate, subtype="PCM_16")
            packet = dict(
                uid=uid,
                question=t["text"],
                heard="",
                notes=manifest.get("notes", ""),
                prior=json.dumps(prior, ensure_ascii=False),
                clip_sha256=sha(clip),
                rating="",
                listened="",
                reason="",
            )
            prior.append(t["text"])
            gap = t["first"] - t["end"] if t["first"] is not None else None
            # The local SDK cancels private preflight work while the
            # listener is still speaking. Keep both counts visible. Only
            # cancellation after a final can interrupt its spoken reply.
            final_at = min((e["ns"] for e in within if e["event"] == "final"), default=end)
            cancelled = [e["ns"] for e in within if e["event"] == "cancelled"]
            post = sum(t >= final_at for t in cancelled)
            valid = bool(
                single
                and t["aligned"]
                and gap is not None
                and gap >= 0
                and len(finals) == len(answers) == 1
                and not answers[0].get("interrupted")
                and not post
                and not any(e["event"] in {"error", "failure"} for e in within)
            )
            yield (
                dict(
                    **base,
                    index=n + 1,
                    recorded=True,
                    question=t["text"],
                    uid=uid,
                    recording=audio_hash,
                    aligned=t["aligned"],
                    samples=gap,
                    ms=t["ms"],
                    finals=len(finals),
                    transcript=json.dumps(finals, ensure_ascii=False),
                    answers=len(answers),
                    cancelled_before_final=len(cancelled) - post,
                    cancelled_after_final=post,
                    valid=valid,
                    timely=bool(valid and 2 * gap < rate),
                ),
                packet,
            )


def run(sources, dest, output=None):
    if not output:
        dest.mkdir(exist_ok=False, parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        rows = [item for folder in sources for item in evidence(folder, Path(tmp) if output else dest)]
        packets = sorted((p for r, p in rows if p), key=lambda p: p["uid"])
        if not output:
            sheet(dest / "review.csv", packets)
            return
        with (dest / "graded.csv").open(newline="") as f:
            grades = list(csv.DictReader(f))
        judged = {}
        for item, r in zip(packets, grades, strict=True):
            if (
                not r.get("reason", "").strip()
                or r["listened"] != "yes"
                or r["rating"] not in RATINGS
                or sha(dest / (item["uid"] + ".flac")) != item["clip_sha256"]
                or {**r, "reason": "", "rating": "", "listened": ""} != item
            ):
                raise ValueError("Invalid rating or changed clip")
            judged[r["uid"]] = r
        table = []
        for row, packet in rows:
            r = judged[packet["uid"]] if packet else {}
            ok = r.get("rating") == "useful" and row.get("valid", False)
            table.append(
                dict(
                    **row,
                    rating=r.get("rating", ""),
                    reason=r.get("reason", ""),
                    useful=ok,
                    success=bool(ok and row.get("timely")),
                    success_without_cancellation=bool(
                        ok and row.get("timely") and not row.get("cancelled_before_final")
                    ),
                )
            )
        columns = list(dict.fromkeys(k for r in table for k in r))
        sheet(output, [{k: r.get(k) for k in columns} for r in table])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("dest", type=Path)
    cli.add_argument("sources", nargs="+", type=Path)
    cli.add_argument("--output", type=Path)
    run(**vars(cli.parse_args()))
