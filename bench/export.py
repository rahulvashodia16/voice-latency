"""Rebuild public artifacts from raw caller recordings and worker events, offline."""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import shutil

import numpy as np
import soundfile as sf

from bench.dialogue import RATE, check
from bench.fixtures import FIXTURES
from bench.model_race import report as race_report
from bench.run import OUT, ROOT, digest, save_json
from bench.run import summarize as score
from bench.scoring import wav_clock
from bench.stats import group, paired, quantile, summarize
from workers.quick import DRAFT_PROMPTS

DEST = ROOT / "results"
NAMES = {"pipecat": "Pipecat", "livekit": "LiveKit", "livekit_realtime": "Realtime"}
ROUTES = {"pcm": "16 kHz", "pcmu": "8 kHz phone", "impaired": "8 kHz + delay", "sip": "Local SIP"}
MODES = {
    "A": "Baseline",
    "B1": "Eager 0.60",
    "B2": "Eager 0.40",
    "C1": "End 0.50",
    "C2": "End 0.90",
    "E": "Eager speech",
    "F": "Early hours draft",
    "G": "Draft + pause check",
    "G5": "Pause check · priority",
    "H": "General draft",
    "H5": "General draft · brief",
    "N": "No preparation",
}
PHASES = {
    "confirm": (
        "Held-out test",
        "Both agents heard the same 24 questions in five matched blocks. The settings were fixed before these calls.",
    ),
    "screen": (
        "Turn detection",
        "The same 12 questions per setting. Eager starts preparing sooner. End changes when a turn is final.",
    ),
    "realtime_control": (
        "Realtime eagerness",
        "OpenAI Realtime answered directly through LiveKit. Each eagerness level received the same 12 questions.",
    ),
    "phone": (
        "Telephony lab",
        "The delayed path adds 50 ms each way, up to 8 ms of jitter and 1% frame loss. All calls stay local. No carrier was involved.",
    ),
    "preempt": (
        "Early speech",
        "LiveKit prepared text or text and speech during an early turn prediction. Both use the same final threshold.",
    ),
    "predict": (
        "Longer questions",
        "Longer questions give the model time to prepare a reply. The control waits for the final words. X024 is the first under-500 example.",
    ),
    "endpoint": (
        "Pause check",
        "The second version tolerates uncertain partial words and can ask Flux to finish a stable office-hours question after a pause. Both versions still wait for a final transcript.",
    ),
    "validation": (
        "New questions",
        "The pause check heard 12 fresh questions per worker. Eight ask about hours, two change direction and two fall outside its scope.",
    ),
    "sip_eagerness": (
        "Eagerness on SIP",
        "OpenAI Realtime via LiveKit heard identical audio at all three settings. Each group contains 24 calls over local SIP with 8 kHz telephone audio.",
    ),
    "sip_fast": (
        "Fast path on SIP",
        "G heard the same 12 questions as New questions. Both agents used authenticated local calls with 8 kHz telephone audio.",
    ),
    "mixed": (
        "General draft",
        "Both agents tried the 24 original test clips again. This exploratory rerun allows early drafts for any topic. Changed words cancel the draft.",
    ),
    "sip_mixed": (
        "General draft on SIP",
        "Six questions per framework, one from each category. These local calls use the general draft and the same questions as a subset of the browser rerun.",
    ),
    "sip_priority": (
        "Faster drafts on SIP",
        "The G5 trial repeated the G phone test in the same order with a shorter prompt, digits, final punctuation and priority processing.",
    ),
}
FOLLOWUP = ("sip_eagerness", "sip_fast", "mixed", "sip_mixed", "sip_priority")
ORDER = [p for p in PHASES if p not in FOLLOWUP] + ["barge", *FOLLOWUP]


def write_csv(path, rows):
    keys = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=keys, lineterminator="\n")
        writer.writeheader()
        for r in rows:
            # Provider text should stay text when imported by a spreadsheet.
            writer.writerow(
                {
                    k: (
                        "'" + v
                        if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@"))
                        else json.dumps(v, sort_keys=True)
                        if isinstance(v, (dict, list))
                        else v
                    )
                    for k, v in r.items()
                }
            )


def model_attempts(tags, events):
    for req in events:
        if req["event"] != "llm_request":
            continue
        match = [e for e in events if e.get("attempt_id") == req["attempt_id"]]
        end = next(
            (e for e in events if e["event"] == "provider_end" and e["turn_id"] == req["turn_id"]), None
        )
        record = dict(
            tags,
            attempt_id=req["attempt_id"],
            turn_id=req["turn_id"],
            request_vs_end_ms=round((req["ns"] - end["ns"]) / 1e6, 2) if end else None,
        )
        for name in (
            "model_token_before_gate",
            "first_token",
            "synthesis_input",
            "first_pcm",
            "voiced_pcm",
            "cancelled",
            "answer",
        ):
            record[name + "_ms"] = next(
                (round((e["ns"] - req["ns"]) / 1e6, 2) for e in match if e["event"] == name), None
            )
        record["spoken_text"] = next(
            (e["text"] for e in match if e["event"] == "answer" and e.get("text")), ""
        )
        record["output_tokens"] = sum(e.get("output_tokens", 0) for e in match if e["event"] == "usage")
        yield record


def turns(tags, events, status):
    # One recording can contain several recognized turns or no user events at all.
    by_turn = group([e for e in events if e.get("turn_id")], "turn_id")
    for (turn,), part in by_turn.items() or [((None,), [])]:

        def text_for(label, part=part):
            return " | ".join(e["text"] for e in part if e["event"] == label and e.get("text"))

        def count(label, part=part):
            return sum(e["event"] == label for e in part)

        yield dict(
            tags,
            turn_id=turn,
            trial_status=status,
            transcript=text_for("raw_final") or text_for("final"),
            committed=text_for("committed"),
            answer=text_for("answer"),
            proposals=count("proposal"),
            requests=count("llm_request"),
            cancellations=count("cancelled"),
            audio_started=count("voiced_pcm"),
        )


def extract(folder, archive, generations, turn_rows):
    r = score(folder)
    h = json.loads((folder / "record.json").read_text())
    events = [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()]
    raw_clock = h.get("clock") or {}
    clock = wav_clock(raw_clock)
    packets = [p for e in events for p in e.get("packets", [])]
    if packets and any(p[1] != 1280 for p in packets):
        raise ValueError(f"Unexpected STT batch in {folder}")
    session = r["session_id"]
    r["session_id"] = "session-" + r["trial_id"] if session else None
    tags = {
        k: r[k]
        for k in (
            "trial_id",
            "session_id",
            "clip_id",
            "pair_id",
            "worker",
            "phase",
            "route",
            "condition",
        )
    }
    attempts = list(model_attempts(tags, events))
    generations.extend(attempts)
    selected = next((a for a in attempts if a["attempt_id"] == r["timed_attempt_id"]), {})
    r["first_text_before_gate_ms"] = (
        selected.get("model_token_before_gate_ms")
        if r["worker"] == "pipecat"
        else selected.get("first_token_ms")
    )
    turn_rows.extend(turns(tags, events, r["status"]))
    for event in events:
        if event["trial_id"] != r["trial_id"] or event["session_id"] != session:
            raise ValueError("Event belongs to the wrong session")
        archive.write(json.dumps({**event, **tags}, separators=(",", ":")) + "\n")
    accepted = next((e for e in events if e["event"] == "realtime_settings"), {})
    if (
        r["condition"] == "D"
        and r.get("ready_ms") is not None
        and (
            accepted.get("type") != "semantic_vad"
            or accepted.get("eagerness") != r["semantic_vad_eagerness"]
        )
    ):
        raise ValueError(f"Unverified Realtime configuration in {folder}")
    config = next((e for e in events if e["event"] == "config"), {})
    native = r["worker"] == "livekit_realtime"
    agent_audio = {e.get("attempt_id") for e in events if e["event"] == "answer" and e.get("text")}
    unused = {e.get("attempt_id") for e in events if e["event"] == "generated"} - agent_audio
    discarded = sum(
        e.get("output_tokens", 0) for e in events if e["event"] == "usage" and e["attempt_id"] in unused
    )

    slot = h["fixture"]
    if digest(FIXTURES / (r["clip_id"] + ".wav")) != slot["sha256"]:
        raise ValueError(f"Input recording mismatch in {folder}")
    if not native and config:
        params = config["settings"]
        r.setdefault("eot_threshold", params["eot_threshold"])
        r.setdefault("eager_eot_threshold", params.get("eager_eot_threshold", "off"))
    r.update(
        spoken_turns="  /  ".join(
            e["text"].strip() + ("…" if e.get("interrupted") else "")
            for e in events
            if e["event"] == "answer" and e.get("text")
        ),
        utc=h["utc"],
        question=slot["text"],
        goal=slot["goal"],
        caller_voice=slot["voice"],
        input_sha256=slot["sha256"],
        stereo_sha256=h.get("recording_sha256"),
        rate=clock.get("rate"),
        input_end_frame=clock.get("inputEnd"),
        preroll_shift_frames=clock.get("offset", 0) - raw_clock.get("offset", 0),
        sink=clock.get("sink", "device" if clock.get("stamps") else None),
        accepted_eagerness=accepted.get("eagerness"),
        realtime_model=accepted.get("model"),
        stt_url=config.get("stt_url"),
        language_model=(config.get("models") or [None, None])[0 if native else 1],
        wire_chars=sum(e["chars"] for e in events if e["event"] == "speech_reserved"),
        returned_tiers=" | ".join(e["tier"] for e in events if e["event"] == "model_tier"),
        stt_s=len(packets) * 0.04,
        packet_ms=40 if packets else None,
        wire_cadence_ms=quantile(np.diff([p[0] for p in packets]) / 1e6),
        generated_without_answer=len(unused),
        uncommitted_output_tokens=discarded,
        confirmed_prep=any(e["event"] == "prediction_accepted" for e in events),
        discarded_prep=any(e["event"] == "prediction_discarded" for e in events),
        requested_end=any(e["event"] == "manual_end_requested" for e in events),
        end_triggers=" | ".join(
            str(e["trigger"]) for e in events if e.get("trigger") and e["event"] == "flux_trigger"
        ),
    )
    if clock.get("network"):
        r.update({k: v for k, v in clock["network"].items() if k != "format"})
    if not native and r["condition"] not in DRAFT_PROMPTS:
        r.update(
            estimated_stt_usd=round(r["stt_s"] * 0.0077 / 60, 8),
            estimated_tts_usd=round(r["tts_chars"] * 0.04 / 1000, 8),
            estimated_llm_usd=round((r["input_tokens"] * 0.4 + r["output_tokens"] * 1.6) / 1e6, 8),
        )
        r["estimated_usd"] = round(sum(v for k, v in r.items() if k.startswith("estimated_")), 8)
    return r


def audio_preview(row, dest):
    folder = OUT / row["phase"] / row["trial_id"]
    meta = json.loads((folder / "record.json").read_text())
    pcm, sr = sf.read(folder / "call.wav")
    blocks = 350
    peaks = np.max(np.abs(pcm[: len(pcm) // blocks * blocks].reshape(blocks, -1, 2)), axis=1)
    series = np.sqrt(peaks / np.maximum(np.max(peaks, axis=0), 0.02)).round(3).T.tolist()
    target = dest / "audio" / (row["trial_id"] + ".wav")
    shutil.copyfile(folder / "call.wav", target)
    return dict(
        id=row["trial_id"],
        worker=row["worker"],
        setting=row["semantic_vad_eagerness"].capitalize()
        if row["condition"] == "D"
        else ROUTES.get(row["route"]) or row["condition"],
        question=row["question"],
        answer=row["spoken_turns"] or row["answer"],
        gap=row["first_speech_ms"],
        status=row["status"]
        + (" · additional claim flagged" if row.get("unsupported") else "")
        + (" · inconclusive at 500 ms" if row.get("crosses_500") else ""),
        end=row["input_end_frame"] / len(pcm),
        first=row["onset_frame"] / len(pcm) if row["onset_frame"] is not None else None,
        history=meta["fixture"]["history"],
        seconds=len(pcm) / sr,
        peaks=series,
    )


def representatives(rows):
    """Show the valid answer nearest the median for each group, plus a failure."""
    selected = []
    for section in rows:
        valid = [r for r in section if r["valid"]]
        if valid:
            middle = quantile([r["first_content_ms"] for r in valid])
            selected.append(min(valid, key=lambda r: abs(r["first_content_ms"] - middle)))
    bad = next(
        (r for section in rows for r in section if r["early"] and r.get("first_speech_ms") is not None),
        None,
    )
    if bad:
        selected.append(bad)
    return selected


def conversations(dest):
    """Include complete, unedited calls separately from fixed-input scores."""
    for path in sorted((OUT / "dialogue").glob("*/record.json")):
        record = json.loads(path.read_text())
        if not record["complete"]:
            continue
        pcm, sr = sf.read(path.with_name("call.wav"), dtype="int16")
        if sr != RATE or digest(path.with_name("call.wav")) != record["recording_sha256"]:
            raise ValueError("Conversation recording mismatch")
        check(pcm, record)
        key = "dialogue/" + path.parent.name
        target = dest / "audio" / (key + ".wav")
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(path.with_name("call.wav"), target)
        save_json(target.with_suffix(".json"), record)
        turns = [
            dict(
                question=t["question"],
                answer=a,
                gap=t["first_audio_ms"],
                start=t["start_frame"] / sr,
                end=t["reply_end_frame"] / sr,
            )
            for t, a in zip(record["turns"], record["answers"], strict=True)
        ]
        yield dict(id=key, worker=record["worker"], seconds=round(len(pcm) / sr, 1), turns=turns)


def dashboard(phase, rows, dest):
    title, description = PHASES[phase]
    keys = {
        "realtime_control": "semantic_vad_eagerness",
        "sip_eagerness": "semantic_vad_eagerness",
        "phone": "route",
    }.get(phase, "condition")
    sections = group(rows, "worker", keys)
    order = (
        list(ROUTES)
        if phase == "phone"
        else ["low", "medium", "high"]
        if keys == "semantic_vad_eagerness"
        else list(MODES)
    )

    def by(key):
        return (key[0], order.index(key[1]) if key[1] in order else 99)

    result = []
    for worker, setting in sorted(sections, key=by):
        part = sections[(worker, setting)]
        label = ROUTES.get(setting, MODES.get(setting, setting.capitalize()))
        metrics = summarize(part)
        estimated = round(sum(r.get("estimated_usd", 0) for r in part), 5)
        if worker != "livekit_realtime" and setting not in DRAFT_PROMPTS:
            metrics.update(
                estimated_usd=estimated,
                estimated_per_valid_usd=round(estimated / metrics["valid"], 5)
                if metrics["valid"]
                else None,
            )
        metrics.update(worker=worker, label=f"{NAMES[worker]} · {label}", setting=setting)
        result.append(metrics)
    examples = representatives([sections[k] for k in sorted(sections, key=by)])
    featured = {
        "screen": ("T071", "T038", "T037", "T020"),
        "predict": ("X024", "X041"),
        "endpoint": ("Q036",),
        "validation": ("V007", "V008", "V022"),
        "phone": ("G003", "G023"),
        "sip_eagerness": ("R001", "R002", "R003"),
        "sip_fast": ("S005", "S006", "S007"),
    }
    for key in featured.get(phase, ()):
        r = next((r for r in rows if r["trial_id"] == key), None)
        if r and r not in examples and r.get("onset_frame") is not None:
            examples.append(r)
    for row in rows:
        if row["passed"] and row not in examples:
            examples.append(row)
    return dict(
        title=title,
        description=description,
        phase=phase,
        rows=result,
        trials=[audio_preview(r, dest) for r in examples],
    )


def matched_clips(rows, phase, base):
    """Compare each prompt to its earlier median. Runs happened at different times."""
    by_clip = {}
    for (part, worker, question), calls in group(rows, "phase", "worker", "clip_id").items():
        if part in (phase, base):
            by_clip.setdefault((worker, question), {})[part] = calls
    result = {}
    for worker in ("livekit", "pipecat"):
        pairs = [v for (w, _), v in by_clip.items() if w == worker and phase in v and base in v]
        if not pairs:
            continue
        changes = {}
        for field in ("first_content_ms", "first_speech_ms", "model_ms"):
            values = []
            for pair in pairs:
                before, after = [
                    quantile(
                        [c.get(field) for c in pair[p] if field != "first_content_ms" or c["valid"]]
                    )
                    for p in (base, phase)
                ]
                if before is not None and after is not None:
                    values.append(round(after - before, 2))
            changes[field] = dict(
                pairs=len(values), median_change_ms=quantile(values), faster=sum(d < 0 for d in values)
            )
        result[worker] = dict(matched_clips=len(pairs), **changes)
    return result


def comparisons(rows):
    stats = {}
    for (phase,), part in group(rows, "phase").items():
        if phase == "confirm":
            stats["held_out"] = paired(part)
            stats["sessions"] = {
                s: {w: summarize(items) for (w,), items in group(block, "worker").items()}
                for (s,), block in group(part, "session_block").items()
            }
        if phase == "phone":
            for (w,), items in group(part, "worker").items():
                for route, ref in [
                    ("pcmu", "pcm"),
                    ("impaired", "pcmu"),
                    ("impaired", "pcm"),
                    ("sip", "pcmu"),
                    ("sip", "pcm"),
                ]:
                    stats[f"phone_{w}_{route}_{ref}"] = paired(items, "route", route, ref)
        if phase in ("screen", "realtime_control", "sip_eagerness", "predict", "preempt", "endpoint"):
            for (w,), items in group(part, "worker").items():
                key = (
                    "semantic_vad_eagerness"
                    if phase in ("realtime_control", "sip_eagerness")
                    else "condition"
                )
                ref = {
                    "screen": "A",
                    "realtime_control": "medium",
                    "sip_eagerness": "medium",
                    "predict": "N",
                    "preempt": "B2",
                    "endpoint": "F",
                }[phase]
                aligned = [dict(r, pair_id=r["clip_id"]) for r in items]
                tests = [(mode, ref) for mode in sorted({r[key] for r in items} - {ref})]
                if phase == "screen":
                    tests.extend([("B2", "B1"), ("C2", "C1")])
                if key == "semantic_vad_eagerness":
                    tests.append(("high", "low"))
                for mode, base in tests:
                    stats[f"{phase}_{w}_{mode}_{base}"] = paired(aligned, key, mode, base)
                    if phase == "sip_eagerness":
                        audio = [
                            dict(
                                r,
                                valid=r.get("first_speech_ms") is not None,
                                first_content_ms=r.get("first_speech_ms"),
                            )
                            for r in aligned
                        ]
                        stats[f"sip_audio_{mode}_{base}"] = paired(audio, key, mode, base)
        if phase == "barge":
            for (w,), items in group(part, "worker").items():
                stats["barge_" + w] = dict(
                    attempts=len(items),
                    recovered=sum(r.get("recovered", False) for r in items),
                    stop_p50=quantile([r.get("stop_ms") for r in items]),
                    delay_p50=quantile([r.get("interrupt_delay_ms") for r in items]),
                    recovery_p50=quantile([r.get("recovery_ms") for r in items]),
                )
    for phase, base in (
        ("mixed", "confirm"),
        ("sip_fast", "validation"),
        ("sip_mixed", "mixed"),
        ("sip_priority", "sip_fast"),
    ):
        matches = matched_clips(rows, phase, base)
        if matches:
            stats[f"{phase}_vs_{base}"] = matches
    return stats


def export(partial=False, dest=DEST):
    dest.mkdir(exist_ok=True, parents=True)
    (dest / "audio").mkdir(exist_ok=True)
    (dest / "manifests").mkdir(exist_ok=True)
    rows = []
    views = []
    generations = []
    turn_rows = []
    with gzip.open(dest / "events.jsonl.gz", "wt") as archive:
        for phase in ORDER:
            source = OUT / phase
            if not (source / "manifest.json").exists():
                if partial or phase in (*FOLLOWUP, "predict", "preempt", "endpoint", "validation"):
                    continue
                raise FileNotFoundError(f"Missing {phase}")
            manifest = json.loads((source / "manifest.json").read_text())
            part = []
            for planned in manifest["plan"]:
                folder = source / planned["trial_id"]
                if not (folder / "record.json").exists() and partial:
                    continue
                row = extract(folder, archive, generations, turn_rows)
                if any(row.get(k) != v for k, v in planned.items() if k != "status"):
                    raise ValueError(f"Trial mismatch {folder.name}")
                part.append(row)
                if row["trial_id"] in {"I01", "I02"} and row.get("stereo_sha256"):
                    shutil.copyfile(folder / "call.wav", dest / "audio" / (folder.name + ".wav"))
            if part and phase != "barge":
                views.append(dashboard(phase, part, dest))
                if phase == "mixed":
                    views[-1]["dialogues"] = list(conversations(dest))
            rows.extend(part)
            save_json(dest / "manifests" / (phase + ".json"), manifest)
            print(phase, len(part), flush=True)
    if len({r["trial_id"] for r in rows}) != len(rows):
        raise ValueError("Repeated trial identifier")
    if not partial and {
        r["trial_id"] for r in rows if r["phase"] in {"screen", "confirm", "realtime_control"}
    } != {f"T{i:03}" for i in range(1, 397)}:
        raise ValueError("Incomplete main experiment")
    write_csv(dest / "attempts.csv", rows)
    write_csv(dest / "turns.csv", turn_rows)
    write_csv(dest / "generations.csv", generations)
    categories = ("phase", "worker", "condition", "semantic_vad_eagerness", "route", "category")
    write_csv(
        dest / "categories.csv",
        [
            dict(zip(categories, key, strict=True), **summarize(part))
            for key, part in group(rows, *categories).items()
        ],
    )
    write_csv(dest / "groups.csv", [dict(phase=g["phase"], **r) for g in views for r in g["rows"]])
    samples = [
        json.loads(x)
        for name in ("model-race", "model-compact")
        if (path := OUT / name / "samples.jsonl").exists()
        for x in path.read_text().splitlines()
    ]
    if samples:
        write_csv(dest / "model-race.csv", list(race_report(samples)))
    paired_models = OUT / "model-paired/samples.jsonl"
    if paired_models.exists():
        trials = [json.loads(x) for x in paired_models.read_text().splitlines()]
        write_csv(dest / "model-paired.csv", list(race_report(trials)))
    save_json(dest / "dashboard.json", views)
    save_json(dest / "comparisons.json", comparisons(rows))
    save_json(
        dest / "versions.json",
        {
            str(p.relative_to(ROOT)): digest(p)
            for p in [
                ROOT / "bench/scoring.py",
                ROOT / "bench/export.py",
                ROOT / "bench/stats.py",
                ROOT / "bench/dialogue.py",
                ROOT / "bench/followup.py",
                ROOT / "bench/model_race.py",
                ROOT / "control/budget.py",
                ROOT / "client/public/duplex.js",
            ]
        },
    )
    for name in [
        "freeze.json",
        "cold.json",
        "clean.json",
        "live-check.json",
        "calibration/results.json",
        "calibration_device/results.json",
        "phone_calibration/results.json",
        "sip_calibration/results.json",
        "sip_followup_calibration/results.json",
        "flux-pilot/samples.jsonl",
        "model-pilot/samples.jsonl",
        "model-race/samples.jsonl",
        "model-compact/samples.jsonl",
        "model-paired/samples.jsonl",
    ]:
        if (OUT / name).is_file():
            shutil.copyfile(OUT / name, dest / name.replace("/", "_"))
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--partial", action="store_true", help="Preview a work in progress.")
    args = parser.parse_args()
    export(args.partial)
