"""Controller-only commitments for independent studies. No fields enter a worker."""

import csv
import hashlib
import json
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import soundfile as sf

from bench.trial import sha
from control.rooms import ROOT


def assessment(manifest, bounds, references):
    """Bind all timing labels and reviewer evidence to the recorded input."""
    if not bounds or not references:
        raise ValueError("Independent evaluation requires bounds and references")
    labels = json.loads(bounds.read_text())
    gold = json.loads(references.read_text())["clips"]
    turns = json.loads(manifest.read_text())["turns"]
    marks = labels["clips"]
    if labels["manifest"] != sha(manifest):
        raise ValueError("Bounds describe a different annotated manifest")
    for items in [turns, gold, marks]:
        names = [r["file"] for r in items]
        if len(names) != len(set(names)) or set(names) != {r["file"] for r in turns}:
            raise ValueError("Duplicate, missing or unexpected evaluation rows")
    keys = {r["file"]: r for r in gold}
    intervals = {r["file"]: r for r in marks}
    for t in turns:
        filename = t["file"]
        clip = manifest.parent / filename
        if clip.resolve().parent != manifest.resolve().parent:
            raise ValueError("Invalid independent waveform name")
        k, b = keys[filename], intervals[filename]
        digest = sha(clip)
        limit = sf.info(clip).duration * 1000
        if b["sha256"] != digest or k["sha256"] != digest or not k["reference"]:
            raise ValueError("Wrong or missing reference")
        if not (
            0 < b["raw"] <= limit
            and 0 < b["low"] <= b["central"] <= b["high"] <= limit
            and b["low"] < b["high"]
            and b["central"] == t["end_ms"]
        ):
            raise ValueError("Invalid interval or changed center")
    return dict(bounds=sha(bounds), references=sha(references), manifest=sha(manifest))


def executables():
    # Site honors this override for ordinary development. The trial and
    # source archive both fingerprint the compiled project copy.
    expected = ROOT / "client/dist"
    if Path(os.getenv("VOICE_CLIENT_DIST", expected)).resolve() != expected.resolve():
        raise ValueError("VOICE_CLIENT_DIST must refer to the recorded client/dist for this study")
    browser = os.environ.get("CHROMIUM_PATH")
    if not browser:
        raise ValueError("Pin CHROMIUM_PATH to the headless shell for independent studies")
    server = (
        os.environ.get("LIVEKIT_SERVER")
        or shutil.which("livekit-server")
        or ROOT / ".local/bin/livekit-server"
    )
    return dict(chromium=sha(Path(browser).resolve()), livekit=sha(Path(server).resolve()))


def register(args, schedule):
    if not args.independent:
        if args.bounds or args.references or args.match:
            raise ValueError("Specify the independent study when supplying labels")
        return
    expected = {"text", "combined"}
    primary = args.independent == "primary"
    if primary:
        expected.add("overlap")
    if (
        set(args.arms) != expected
        or set(args.worker) != {"livekit", "pipecat"}
        or args.conversation
        or args.sip
        or args.eagerness != "high"
        or args.seed != 64102
        or len(schedule["order"]) != 48 * len(expected)
    ):
        raise ValueError("Settings disagree with independent protocol")
    if primary == bool(args.match):
        raise ValueError("Only the additional evaluation must point at the primary folder")
    for plan in schedule["plans"].values():
        settings = plan["settings"]
        if settings["strategy"] in {"assisted", "local-voice"}:
            # A missing model directory yields an empty glob in the trial
            # snapshot. Refuse a study that would silently lose its decoder.
            from scripts.models import PARAKEET, PHONON

            model = "parakeet-v2" if (settings["preview_asr"] or "").split("-")[0] == "v2" else "parakeet"
            required = {f".local/models/{model}/{n}" for n in PARAKEET}
            if settings["strategy"] == "local-voice":
                required.update(f".local/models/phonon/{n}" for n in PHONON)
            if not required <= plan["sources"].keys():
                raise ValueError("Incomplete local model in the independent plan")
    proof = assessment(args.input, args.bounds, args.references)
    clips = json.loads(args.references.read_text())["clips"]
    if len({c["sha256"] for c in clips}) != 24:
        raise ValueError("Expected 24 distinct recordings")
    if primary:
        for key in ("speaker", "document"):
            if len({c[key] for c in clips if c.get(key)}) != 24:
                raise ValueError("Expected distinct participants and documents")
    schedule.update(independent=args.independent, evidence=proof, binaries=executables())


def matched(schedule, previous):
    from bench.seal import verify

    path = previous / "schedule.json"
    first = json.loads(path.read_text())
    verify(previous, first)
    if first.get("independent") != "primary" or schedule["independent"] != "secondary":
        raise ValueError("First study must be primary")
    for key in ("driver", "binaries", "source_sha256", "seed"):
        if first[key] != schedule[key]:
            raise ValueError(f"Independent implementation drift: {key}")
    for arm, plan in schedule["plans"].items():
        earlier = first["plans"][arm]
        if set(earlier["samples"].values()) & set(plan["samples"].values()):
            raise ValueError("Repeated independent waveform")
        for key in ("settings", "sources", "calls"):
            if earlier[key] != plan[key]:
                raise ValueError(f"Independent strategy drift: {key}")
    schedule["primary_schedule"] = sha(path)


def check_listeners(schedule, paths, manifest, primary, secondary, bounds, references):
    """Rebuild the exact packets and verify immutable CSV fields and actual audio."""
    if assessment(manifest, bounds, references) != schedule["evidence"]:
        raise ValueError("Independent review inputs changed")
    verify_packets(paths, manifest, primary, secondary, bounds, references)


def verify_packets(paths, manifest, primary, secondary, bounds=None, references=None):
    """Check two review packets against the original evidence before scoring."""
    from bench.listening import export

    if not secondary or primary.resolve() == secondary.resolve():
        raise ValueError("Separate duplicate ratings required")
    with TemporaryDirectory() as tmp:
        a, b = Path(tmp) / "first", Path(tmp) / "second"
        export(manifest, paths, a, bounds=bounds, references=references, duplicate=b)
        for packet, rating in [(a, primary), (b, secondary)]:
            with (packet / "review.csv").open(newline="") as f:
                reader = csv.DictReader(f)
                expected = {i["uid"]: i for i in reader}
                columns = reader.fieldnames
            with rating.open(newline="") as f:
                reader = csv.DictReader(f)
                if reader.fieldnames != columns:
                    raise ValueError("Changed listener columns")
                for decision in reader:
                    if None in decision or None in decision.values():
                        raise ValueError("Invalid review row")
                    uid = decision["uid"]
                    row = expected.pop(uid, None)
                    if not row or any(
                        decision.get(k) != v
                        for k, v in row.items()
                        if k not in {"opening", "complete", "safe", "listened", "note"}
                    ):
                        raise ValueError("Changed evidence in listener packet")
                    if sha(rating.parent / (uid + ".flac")) != row["clip_sha256"]:
                        raise ValueError("Listener heard different recording")
            if expected:
                raise ValueError("Missing listening decisions")


def alignment(x, clip, start, end, reference_end, rate):
    """Every independent item must pass the whole and tail correlation gates."""
    import numpy as np

    def corr(sample, ref):
        if (
            len(sample) != len(ref)
            or min(len(sample), len(ref)) < 2
            or min(np.ptp(sample.astype(float)), np.ptp(ref.astype(float))) == 0
        ):
            return 0.0
        value = float(np.corrcoef(sample, ref)[0, 1])
        return value if np.isfinite(value) else 0.0

    whole = corr(x[start : start + len(clip)], clip)
    n = min(reference_end, rate // 2)
    last = corr(x[end - n : end], clip[reference_end - n : reference_end])
    return dict(
        whole_corr=whole,
        tail_corr=last,
        drift_samples=int(end - start - reference_end),
        aligned=min(whole, last) >= 0.98,
    )


def receipt_matches(ledger, charged):
    if not ledger or not charged:
        return False
    totals = {}
    for p, v in ledger.items():
        if any(type(v.get(k)) is not int or v[k] < 0 for k in ("posted", "unresolved", "reserved")):
            return False
        totals[p] = v["posted"] + v["unresolved"]
        if not 0 < totals[p] <= v["reserved"]:
            return False
    return {k: v for k, v in charged.items() if v} == totals


def verify_runtime(data, settings):
    """Compare the received worker configuration with the controller's frozen plan."""
    from workers.tiers import PROFILES

    trace = data["events"]
    config = trace[0]
    variant = data["variant"]
    strategy = settings["strategy"]
    switches = {k: settings[k] for k in ("native_end", "text_only", "confirmed_only", "max_drafts")}
    if settings.get("direct_values"):
        switches["direct_values"] = True
    if settings.get("complete_voice"):
        switches["complete_voice"] = True
    if settings.get("clarify_missed"):
        switches["clarify_missed"] = True
    if settings.get("verify_missed"):
        switches["verify_missed"] = True
    if settings.get("recover_speech"):
        switches["recover_speech"] = True
    if settings.get("guard_last_word"):
        switches["guard_last_word"] = True
    if settings.get("clarify_ambiguity"):
        switches["clarify_ambiguity"] = True
    if settings.get("resolve_disputes"):
        switches["resolve_disputes"] = True
    if settings.get("worded"):
        switches["worded"] = True
    if settings.get("join_previews"):
        switches["join_previews"] = True
    ready = [(e["strategy"], e["model"], e["tier"]) for e in trace if e["event"] == "cloud_ready"]
    if (
        config.get("event") != "config"
        or config.get("condition") != "live"
        or config.get("settings", {}).get("eagerness") != settings["eagerness"]
        or config.get("empty_history") is not True
        or config.get("notes_sha256") != hashlib.sha256(data["notes"].encode()).hexdigest()
        or config.get("experiment") != switches
        or (strategy != "overlap" and variant.get("experiment") != switches)
        or any(
            k not in source or source[k] != settings[k]
            for k in ("preview_asr", "isolated_input")
            for source in (config, variant)
        )
        or ready != [(strategy, *PROFILES[settings["answer_profile"]])]
    ):
        raise ValueError("Worker configuration differs from the frozen experiment")
    if strategy in {"assisted", "local-voice"}:
        preview = [e for e in trace if e["event"] == "preview_connected"]
        mode = settings["preview_asr"] or "small"
        if preview:
            if [(e.get("source"), e.get("mode")) for e in preview] != [("local", mode)]:
                raise ValueError("Different preview recognizer")
        elif not any(e["event"] == "preview_unavailable" for e in trace):
            raise ValueError("Missing preview startup evidence")


def repeat_requests(trace):
    """Isolated v23 rooms only. The legacy trace cannot prove dispatch.

    The primary lane can start twice for the same normalized key after a
    failed draft. A concurrent backup is not a second primary. Treat an
    uncertain repeat as a miss without charging it as a verified retry.
    """
    from workers.cloud import key

    prior = {}
    errors = repeated = 0
    for e in trace:
        if e["event"] == "draft_error":
            errors += 1
        elif e["event"] == "draft_request" and e.get("backup") is False:
            k = key(e["text"])
            if k in prior and prior[k] < errors:
                repeated += 1
            prior[k] = errors
    return repeated


def check_trace(item, trace, *, trigger="flux_trigger"):
    """Isolated questions own the entire room, including setup before microphone onset."""
    from workers.cloud import key

    failures = item["failures"]

    def fail(code):
        if code not in failures:
            failures.append(code)

    finals = [e for e in trace if e["event"] == "final" and e.get("text", "").strip()]
    releases = [e for e in trace if e["event"] == "release"]
    answers = [e for e in trace if e["event"] == "answer"]
    # Both overlap and the experimental family log each primary EndOfTurn
    # before deciding whether to merge a continuation privately.
    triggers = [e for e in trace if e["event"] == trigger]
    item["provider_finals"] = len(triggers)
    item["sdk_finals"] = len(finals)
    item["continuations"] = sum(e["event"] == "continuation" for e in trace)
    item["resumptions"] = sum(e["event"] == "resumed" for e in trace)
    item["preview_unavailable"] = any(e["event"] == "preview_unavailable" for e in trace)
    # Older overlap traces do not identify whether a failed private draft was
    # replaced after dispatch. Report these errors separately from explicit retries.
    item["draft_errors"] = sum(e["event"] == "draft_error" for e in trace)
    item["admission_refusals"] = sum(e["event"] == "admission_refused" for e in trace)
    item["answers"] = len(answers)
    item["retries"] = sum(e["event"] in {"speech_retry", "draft_retry"} for e in trace)
    if item["provider_finals"] != 1:
        fail("split_provider_final" if item["provider_finals"] else "missing_provider_final")
    elif len(finals) == 1 and triggers[0]["ns"] > finals[0]["ns"]:
        fail("late_provider_final")
    if len(finals) != 1:
        fail("split" if finals else "missing_final")
    elif any(
        e["ns"] < finals[0]["ns"] or key(e.get("request", "")) != key(finals[0]["text"])
        for e in releases
    ):
        fail("unmatched_release")
    if not releases or not all(e.get("text", "").strip() for e in releases):
        fail("no_new_answer")
    if len(answers) != 1:
        fail("duplicate_answer" if answers else "incomplete_answer")
    elif (
        not (answers[0].get("text") or "").strip()
        or answers[0].get("interrupted") is not False
        or any(e["ns"] > answers[0]["ns"] for e in releases)
    ):
        fail("incomplete_answer")
    elif releases and answers[0]["text"].split() != " ".join(
        e.get("text", "") for e in releases
    ).split():
        fail("unverified_completion")
    item["unverified_repeats"] = repeat_requests(trace)
    if item["unverified_repeats"]:
        fail("unverified_repeat")
    if item["retries"]:
        fail("provider_retry")
    for e in trace:
        if e["event"] == "history_skipped":
            fail(
                "incomplete_playout"
                if e.get("reason") == "incomplete_or_changed"
                and e.get("voiced", 0) < e.get("released", 0)
                else "unverified_completion"
            )
    if any(e["event"] in {"failure", "error", "provider_error"} for e in trace):
        fail("pipeline_error")


def check_submission(row, trace):
    """Require a positive local receipt on new single-turn adaptive recordings."""
    commits = [e for e in trace if e["event"] == "history_committed"]
    releases = [e for e in trace if e["event"] == "release"]
    record = commits[0] if len(commits) == 1 else {}
    samples = record.get("native_samples")
    row["history_commits"] = len(commits)
    row["native_samples"] = samples if type(samples) is int else None
    if (
        type(samples) is not int or samples <= 0
        or not releases or type(record.get("phrases")) is not int
        or record["phrases"] != len(releases)
        or type(record.get("ns")) is not int
        or any(type(e.get("ns")) is not int or e["ns"] > record["ns"] for e in releases)
        or any(e["event"] in {"output_fault", "stale_capture_drained", "history_skipped"} for e in trace)
    ):
        row["failures"].append("unverified_output")


def enrich(items, path, manifest, events, arm, costs, settings):
    """Apply strict single-call eligibility before adjudication."""
    from bench.device import read_inputs
    from bench.scoring import speech_regions

    clips = read_inputs(manifest, 48000)[1]
    ends = {e["label"]: e for e in events if e["arm"] == arm and e["state"] != "start"}
    for item in items:
        event = ends.get(item["label"], {})
        item["strict"] = True
        item["wall_seconds"] = event.get("elapsed")
        item["ledger_delta"] = event.get("ledger_delta")
        item["cost_verified"] = False
        if event.get("state") != "recorded":
            item["failures"].append("incomplete_block")
            costs[arm] = None
        if not item["recorded"]:
            costs[arm] = None
            continue
        file = path / (item["label"] + ".json")
        data = json.loads(file.read_text())
        verify_runtime(data, settings)
        stream, rate = sf.read(file.with_suffix(".flac"), dtype="int16")
        (t,) = data["turns"]
        if rate != 48000:
            raise ValueError("Different route in independent result")
        measurement = alignment(
            stream[:, 0],
            clips[item["index"] - 1],
            t["start"],
            t["end"],
            round(t["end_ms"] * rate / 1000),
            rate,
        )
        measurement["aligned"] &= item["aligned"]
        item.update(measurement)
        if not item["aligned"]:
            item["failures"].append("uncertain_alignment")
        if any(a < t["start"] for a, _ in speech_regions(stream[:, 1], rate)):
            item["failures"].append("premature_return")
        trace = data["events"]
        hybrid = settings["strategy"] in {"hybrid", "hybrid-v2"}
        check_trace(item, trace, trigger="transcription_trigger" if hybrid else "flux_trigger")
        timeline = [e for e in trace if e["event"] == "generation_sent"]
        item["authorized_generations"] = len(timeline) if arm != "overlap" else None
        item["intent_generations"] = (
            sum(bool(e.get("intent")) for e in timeline) if arm != "overlap" else None
        )
        item["completed_usage"] = sum(
            e["event"] == "usage" and e.get("status") == "response.completed" for e in trace
        )
        item["dispatched_generations"] = (
            sum(e["event"] == "provider_sent" and e["provider"] == "openai" for e in trace)
            if arm != "overlap"
            else None
        )
        receipts = [e["micros"] for e in trace if e["event"] == "reservations"]
        item["ledger"] = receipts[0] if len(receipts) == 1 else None
        item["cost_verified"] = receipt_matches(item["ledger"], item["ledger_delta"])
        if not item["cost_verified"]:
            costs[arm] = None
