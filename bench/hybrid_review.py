"""Paired development calls with local primary recognition and local voice."""

import argparse
import asyncio
import hashlib
import io
import json
import os
import zipfile
from pathlib import Path
from types import SimpleNamespace

from bench import (
    device,
    listening,
    outcomes,
    paired,
    scribe_audit,
    seal,
    study_guard,
    study_report,
    trial,
)
from bench.transfer_trial import check_mic
from scripts.alternate_asr import VERSIONS
from scripts.models import PARAKEET, PHONON
from workers.hybrid import SPEAKER, recognizer_model
from workers.tiers import PROFILES

STUDY = Path("results/engineering/development/local-primary")
COUNTS = {"public": 31, "requests": 24}
ARMS = ("hybrid", "hybrid-v2")
SEED = 203150


def read(path):
    return json.loads(path.read_bytes())


def blob(data):
    return (json.dumps(data, ensure_ascii=False, sort_keys=True) + "\n").encode()


def check(condition, label):
    if not condition:
        raise ValueError(label)


def methods(additional=()):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as pkg:
        extra = [
            "hybrid_review", "scribe_audit", "mic_capture", "transfer_trial", "spend",
            "study_paths", "runtime_check", "path_analysis", "transcription", "development",
        ]
        for p in [
            STUDY / "PROTOCOL.md", *additional, *(Path("bench") / f"{name}.py" for name in extra),
            *(Path("tests") / f"test_{name}.py" for name in ("hybrid_review", "scribe_audit", "hybrid_v2", "primary_v2")),
        ]:
            pkg.writestr(zipfile.ZipInfo(str(p)), p.read_bytes(), zipfile.ZIP_DEFLATED)
    return output.getvalue()


def validate(plans, n):
    check(set(plans) == set(ARMS), "Expected both local policies")
    waves = None
    for arm, p in plans.items():
        s = p["settings"]
        check(s["strategy"] == arm and s["pcm"] and s["isolated_input"] and s["separate"]
              and s["preview_asr"] is None and not s["sip"] and s["answer_profile"] == "luna-default"
              and s["eagerness"] == "high", "Wrong route")
        check(p["calls"] == {
            f"{worker}-{i:02}": [i] for worker in ("livekit", "pipecat") for i in range(1, n + 1)
        }, "Incomplete call plan")
        check(len(p["samples"]) == n and waves in (None, p["samples"]), "Different recordings")
        waves = p["samples"]
        pins = {"phonon": PHONON}
        if arm == "hybrid-v2":
            pins["parakeet-v2"] = VERSIONS["v2"][1]
        else:
            pins["parakeet"] = PARAKEET
        for name, files in pins.items():
            for k, v in files.items():
                check(p["sources"].get(f".local/models/{name}/{k}") == v, "Missing model pin")
    a, b = (plans[arm] for arm in ARMS)
    check(dict(a["settings"], strategy="hybrid-v2") == b["settings"], "Unmatched settings")
    check(a["manifest"] == b["manifest"], "Unmatched manifest")


def design(root, panel):
    manifest = Path("bench/callers") / panel / "input.json"
    cfg = paired.parser().parse_args([
        str(manifest), str(root / "calls"), "--arms", *ARMS, "--isolated-input", "--seed", str(SEED)
    ])
    _, _, body = paired.prepare(cfg)
    validate(body["plans"], COUNTS[panel])
    body["source_sha256"] = seal.digest(seal.assemble(body["plans"]))
    evidence = dict(schedule=body, methods=seal.digest(methods()), panel=panel)
    return cfg, body, hashlib.sha256(blob(evidence)).hexdigest()


def verify_runtime(data, plan):
    settings, trace = plan["settings"], data["events"]
    study_guard.verify_runtime(data, settings)
    config, network, v = trace[0], data["network"], data["variant"]
    recognition = recognizer_model(settings["strategy"])
    check(
        config["models"] == [recognition, PROFILES[settings["answer_profile"]][0], SPEAKER]
        and config["voice"] == "default" and config["stt_url"] is None
        and config["cloud"] is True and config["pcm"] is True and not data["notes"]
        and data["rate"] == 48000 and network["chromium"] and len(network["inbound"]) == 2
        and [e.get("packet_ms") for e in trace if e["event"] == "pcm_uplink"] == [10]
        and [e.get("models") for e in trace if e["event"] == "stt_connected"] == [[recognition]]
        and v["engine_sha256"] == plan["sources"]["workers/cloud.py"]
        and v["tiers_sha256"] == plan["sources"]["workers/tiers.py"]
        and {"hybrid.py", "recognize.py", "adaptive.py", "response_text.py"} <= v["implementation"].keys()
        and all(plan["sources"].get("workers/" + f) == h for f, h in v["implementation"].items()),
        "Unverified local route",
    )


def calls(cfg, body, *, verify=verify_runtime):
    root = cfg.out
    schedule = root / "schedule.json"
    check(read(schedule) == body, "Different call plan")
    seal.verify(root, body)
    events = [json.loads(line) for line in (root / "blocks.jsonl").read_bytes().splitlines()]
    costs = outcomes.receipt_windows(body["order"], events, trial.sha(schedule))
    check(sum(e["state"] == "start" for e in events) == len(body["order"]), "Unfinished schedule")
    dirs = {k: paired.config(cfg, k).out for k in body["plans"]}
    receipts = {}
    for arm, folder in dirs.items():
        plan, log = trial.load_plan(folder)
        check(plan == body["plans"][arm], "Changed nested plan")
        entries = [e for e in events if e["arm"] == arm]
        check([e.get("offered", e["label"]) for e in log if e["state"] in {"started", "setup_failed"}]
              == [e["label"] for e in entries if e["state"] == "start"], "Different attempt order")
        saved = {e["label"] for e in log if e["state"] == "recorded"}
        check(saved == {e["label"] for e in entries if e["state"] == "recorded"}, "Recording mismatch")
        for call in paired_review_paths(folder, cfg.input):
            verify(read(call), plan)
        receipts[arm] = trial.sha(folder / ".trial/attempts.jsonl")
    receipts.update(schedule=trial.sha(schedule), blocks=trial.sha(root / "blocks.jsonl"))
    return dirs, events, costs, receipts


def paired_review_paths(folder, manifest):
    from bench.cloud_review import journal_paths
    return journal_paths([folder], manifest)


def reviewed(dirs, manifest):
    from bench.cloud_review import check as verify_call
    proof, cost = {}, 0
    for arm, folder in dirs.items():
        for path in paired_review_paths(folder, manifest):
            data, pcm = verify_call(path, manifest)
            meta = scribe_audit.stamp(path, pcm, data["rate"])
            check(scribe_audit.verify(path, meta) == "saved", "Missing independent audit")
            proof[f"{arm}/{path.stem}"] = trial.sha(path.with_suffix(".audit.json"))
            cost += meta["micros"]
    return dict(audits=proof, audit_micros=cost)


def restrictions(row, data, flac, clip, *, trigger="transcription_trigger"):
    ends = data["events"]
    revoked = after = False
    for event in ends:
        kind = event["event"]
        if kind == trigger:
            after, revoked = True, False
        elif after and kind in {"endpoint_abandoned", "continuation", "speech_start", "control_stop", "resumed"}:
            revoked = True
        elif revoked and kind == "release":
            row["failures"].append("withdrawn_release")
            break
    if (
        not check_mic(flac, clip, row) or data["network"]["gaps"]
        or any(e["event"] == "packet_gap" for e in ends)
    ):
        row["aligned"] = False
        row["failures"].append("damaged_audio")
    study_guard.check_submission(row, ends)
    row["local_retries"] = sum(e["event"] == "recognition_retry" for e in ends)
    row["local_drops"] = sum(e["event"] == "local_update_dropped" for e in ends)


def score(
    cfg, body, dirs, events, costs, *, references=None, trigger="transcription_trigger", extra=None
):
    primary, secondary = (cfg.out.parent / name / "graded.csv" for name in ("first", "second"))
    study_guard.verify_packets(dirs.values(), cfg.input, primary, secondary, references=references)
    items = []
    clips = device.read_inputs(cfg.input, 48000)[1]
    for arm, folder in dirs.items():
        group = list(outcomes.rows(folder, cfg.input))
        check(len(group) == 2 * len(clips), "Incomplete opportunities")
        study_guard.enrich(group, folder, cfg.input, events, arm, costs, body["plans"][arm]["settings"])
        for row in group:
            row.update(arm=arm, low=row["center"] - 20, high=row["center"] + 20)
            if row["recorded"]:
                p = folder / (row["label"] + ".json")
                data = read(p)
                restrictions(row, data, p.with_suffix(".flac"), clips[row["index"] - 1], trigger=trigger)
                if extra is not None:
                    extra(row, data)
        items.extend(group)
    results, agreement = study_report.grades(
        items, study_report.read_reviews(primary), study_report.read_reviews(secondary)
    )
    groups = {k: [r for r in results if r["arm"] == k] for k in body["plans"]}
    summary = study_report.match(groups, costs)
    summary.update(agreement=agreement, first=trial.sha(primary), second=trial.sha(secondary))
    return results, summary


async def main(args):
    os.umask(0o077)
    cfg, body, locked = design(args.root, args.panel)
    await execute(args, cfg, body, locked, methods(), STUDY / args.panel)


async def execute(
    args, cfg, body, locked, code, destination, *, verify=verify_runtime,
    references=None, trigger="transcription_trigger", extra=None,
):
    """Run the same blinded evaluation for an independently pinned paired design."""
    root = args.root
    step = args.command
    check(args.paid == (step in {"collect", "audit"}), "Only collect and audit require --paid")
    lock = root / "plan.json"
    if step == "plan":
        root.mkdir(parents=True)
        (root / "method.zip").write_bytes(code)
        lock.write_bytes(blob(dict(lock=locked, schedule=body, panel=args.panel)))
        print("plan", locked, "offers", len(body["order"]))
        return
    check(args.lock == locked and read(lock) == dict(lock=locked, schedule=body, panel=args.panel)
          and (root / "method.zip").read_bytes() == code, "Unsealed experiment")
    if step == "collect":
        cfg.paid, cfg.resume = True, args.resume
        await paired.run(cfg)
    dirs, events, costs, receipts = calls(cfg, body, verify=verify)
    observed = hashlib.sha256(blob(receipts)).hexdigest()
    if step in {"collect", "verify"}:
        print("recordings", observed)
        return
    check(args.calls == observed, "Wrong recordings")
    if step == "audit":
        await scribe_audit.run(SimpleNamespace(folders=dirs.values(), manifest=cfg.input, paid=True))
    audits = reviewed(dirs, cfg.input)
    digest = hashlib.sha256(blob(audits)).hexdigest()
    if step in {"audit", "check"}:
        print("audits", digest, audits["audit_micros"])
        return
    check(args.audits == digest, "Wrong transcript seal")
    if step == "listen":
        n = listening.export(
            cfg.input, dirs.values(), root / "first", references=references, duplicate=root / "second"
        )
        print("listening", n)
        return
    items, summary = score(
        cfg, body, dirs, events, costs, references=references, trigger=trigger, extra=extra,
    )
    summary.update(
        method=locked, panel=args.panel, receipts=receipts, observed=observed, scribe=audits,
        schedule_sha256=receipts["schedule"], source_sha256=body["source_sha256"],
    )
    dest = args.destination or destination
    dest.mkdir(parents=True)
    for name, data in (("summary", summary), ("turns", items)):
        (dest / (name + ".json")).write_bytes(blob(data))
    (dest / "method.zip").write_bytes(code)
    (dest / "source.zip").write_bytes((cfg.out / "source.zip").read_bytes())
    (dest / "schedule.json").write_bytes((cfg.out / "schedule.json").read_bytes())
    print({key: pair["success"] for key, pair in summary["contrasts"].items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "collect", "verify", "audit", "check", "listen", "score"))
    parser.add_argument("root", type=Path)
    parser.add_argument("--panel", choices=tuple(COUNTS), required=True)
    for key in ("lock", "calls", "audits"):
        parser.add_argument("--" + key)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--paid", action="store_true")
    parser.add_argument("--destination", type=Path)
    asyncio.run(main(parser.parse_args()))

