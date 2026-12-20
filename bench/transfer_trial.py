"""Private independent browser transfer. Only collect --paid and audit --paid may spend.

Nothing from the design or assessment is
passed into a worker. Only the ordinary device.browser_call route is used.
"""

import argparse
import asyncio
import csv
import hashlib
import io
import json
import math
import os
import statistics
import sys
import time
import zipfile
from collections import Counter, defaultdict
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from bench import (
    annotations,
    cloud_review,
    device,
    listening,
    outcomes,
    paired,
    seal,
    study_guard,
    study_report,
    trial,
)
from bench.mic_capture import verify_clips
from control.budget import CLOUD_LIMITS
from control.rooms import ROOT
from workers.cloud import LEDGER
from workers.common import ADAPTIVE_STRATEGIES, PREVIEW_ASR, STT_MODEL, STT_URL, TTS_MODEL, VOICE
from workers.tiers import PROFILES

STUDY = "transfer-v1"
SEED = 64102
N = 24
WORKERS = ("livekit", "pipecat")
CAPS = dict(deepgram=50_000_000, elevenlabs=50_000_000, openai=70_000_000)
HOME = ROOT / ".local/work/hr-next-panel"
PANEL = HOME / "panel"
RUN = HOME / STUDY
CALLER = RUN / "caller"
OUT = RUN / "calls"
MANIFEST = CALLER / "annotated.json"
BOUNDS = CALLER / "bounds.json"
REFERENCES = PANEL / "review-only.json"
SCHEDULE = OUT / "schedule.json"
BLOCKS = OUT / "blocks.jsonl"
DESIGN = RUN / "design.json"
REVIEWS = RUN / "listening"
DUPLICATE = RUN / "duplicate"
SOURCE = Path(__file__).resolve()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def encode(obj):
    return (json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n").encode()


def decode(blob):
    def pairs(items):
        obj = dict(items)
        require(len(items) == len(obj), "Duplicate keys in study record")
        return obj

    data = json.loads(blob, object_pairs_hook=pairs)
    encode(data)  # reject non-finite numbers
    return data


def read(path, digest=None):
    require(not path.is_symlink(), "Linked evidence")
    data = path.read_bytes()
    if digest is not None:
        require(seal.digest(data) == digest, "Wrong external commitment for " + path.name)
    return decode(data)


def create(path, data):
    with path.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    return seal.digest(data)


def layout(arms):
    require(len(arms) == len(set(arms)) == 2, "Expected two different policies")
    labels = {f"{w}-{i:02}": [i] for w in WORKERS for i in range(1, N + 1)}
    order = paired.schedule(arms, list(labels), SEED)
    require(len(order) == 4 * N, "Incomplete paired trial")
    first, units = Counter(), []
    for left, right in zip(order[::2], order[1::2], strict=True):
        require(
            left["label"] == right["label"] and {left["arm"], right["arm"]} == set(arms),
            "Not a matched block",
        )
        units.append(left["label"])
        first[left["label"].partition("-")[0], left["arm"]] += 1
    require(
        sorted(units) == sorted(labels) and all(first[w, a] == N // 2 for w in WORKERS for a in arms),
        "Unbalanced trial",
    )
    return labels, order


def configs(spec, manifest=MANIFEST):
    args = paired.parser().parse_args(
        [
            str(manifest),
            str(OUT),
            "--arms",
            *spec["arms"],
            "--strategy",
            "assisted",
            "--seed",
            str(SEED),
            "--eagerness",
            "high",
            "--preview-asr",
            spec["preview_asr"],
            "--isolated-input",
            *(["--max-drafts", str(spec["max_drafts"])] if spec["max_drafts"] is not None else []),
        ]
    )
    return args, {a: paired.config(args, a) for a in args.arms}


def validate_plans(arms, plans):
    from scripts.alternate_asr import VERSIONS
    from scripts.models import PARAKEET, PHONON

    labels, order = layout(arms)
    require(set(plans) == set(arms), "Unexpected policies")
    for plan in plans.values():
        s = plan["settings"]
        require(plan["calls"] == labels and s["worker"] == list(WORKERS), "Unmatched offers")
        require(
            s["separate"]
            and s["pcm"]
            and s["isolated_input"]
            and s["eagerness"] == "high"
            and not (s["sip"] or s["short_buffer"] or s["impairment"] or s["only"])
            and s["seed"] == SEED
            and s["strategy"] in {"assisted", "local-voice", "overlap"}
            and s["answer_profile"] in PROFILES,
            "Unexpected independent settings",
        )
        if s["strategy"] != "overlap":
            mode = s["preview_asr"].split("-")[0]
            require(mode in {"small", "v2"}, "Use a pinned recognizer")
            models = {"parakeet-v2": VERSIONS["v2"][1]} if mode == "v2" else {"parakeet": PARAKEET}
            if s["strategy"] == "local-voice":
                models["phonon"] = PHONON
            for name, pins in models.items():
                for path, digest in pins.items():
                    require(
                        plan["sources"].get(f".local/models/{name}/{path}") == digest,
                        "Unpinned or missing model",
                    )
    require(len({encode(p["settings"]) for p in plans.values()}) == 2, "Identical configurations")
    return order


def methods():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for f in (
            SOURCE,
            SOURCE.with_name("mic_capture.py"),
            HOME / "history.py",
            HOME / "panel.py",
            HOME / "study-design.md",
        ):
            archive.writestr(zipfile.ZipInfo(f.name), f.read_bytes())
    return out.getvalue()


def programs():
    require({k: v * 10000 for k, v in CLOUD_LIMITS.items()} == CAPS, "Unexpected provider caps")
    (vad,) = (ROOT / "workers/pipecat/.venv/lib").glob("python*/site-packages/pipecat/audio/vad")
    return dict(
        **study_guard.executables(),
        host=trial.sha(Path(sys.executable)),
        workers={w: trial.sha(ROOT / f"workers/{w}/.venv/bin/python") for w in WORKERS},
        silero=trial.sha(vad / "silero.py"),
        vad=trial.sha(vad / "data/silero_vad.onnx"),
    )


def solution(plans):
    return {arm: {key: p[key] for key in ("settings", "sources", "calls")} for arm, p in plans.items()}


def commitment(spec, plans):
    order = validate_plans(spec["arms"], plans)
    code = seal.assemble(plans)
    extra = methods()
    lock = dict(
        independent=STUDY,
        spec=spec,
        seed=SEED,
        order=order,
        caps_micros=CAPS,
        plans=solution(plans),
        binaries=programs(),
        source_sha256=seal.digest(code),
        methods_sha256=seal.digest(extra),
    )
    return lock, code, extra


def preregistration(lock):
    authored = (HOME / "study-design.md").read_bytes()
    require(authored.strip(), "Supply study objective and decision criteria")
    digest = seal.digest(encode(lock))
    return (
        authored
        + b"\n\n## Frozen control, candidate, order and implementation\n\n"
        + ("Design SHA-256 " + digest + "\n\n~~~json\n").encode()
        + encode(lock)
        + b"~~~\n"
    )


def design(args):
    require(
        not any(p.exists() for p in [RUN, PANEL, HOME / "study-plan.md", HOME / "inventory.lock.json"]),
        "Already registered",
    )
    spec = dict(
        arms=[args.control, args.candidate], preview_asr=args.preview_asr, max_drafts=args.max_drafts
    )
    # Settings and code must be bound before seeing any actual clips.
    with TemporaryDirectory() as tmp:
        dummy = Path(tmp) / "placeholder"
        create(dummy, b"")
        _, cfg = configs(spec, dummy)
        fake = {"turns": [{"file": dummy.name} for _ in range(N)]}
        lock, source, extra = commitment(spec, {a: trial.freeze(c, fake) for a, c in cfg.items()})
    doc = preregistration(lock)
    RUN.mkdir(mode=0o700)
    OUT.mkdir(mode=0o700)
    create(OUT / "source.zip", source)
    create(OUT / "methods.zip", extra)
    digest = create(DESIGN, encode(lock))
    plan = create(HOME / "study-plan.md", doc)
    return dict(design_sha256=digest, study_plan_sha256=plan)


def panel_identity(anchor):
    lock = read(DESIGN, anchor["design_sha256"])
    require((HOME / "study-plan.md").read_bytes() == preregistration(lock), "Preregistration changed")
    inventory = read(HOME / "inventory.lock.json", anchor["inventory_sha256"])
    for name in ("panel.py", "history.py", "study-plan.md"):
        require(inventory["code"][name] == trial.sha(HOME / name), "Selector changed")
    expected = read(PANEL / "panel.lock.json", anchor["panel_sha256"])
    names = [f"{i:02}.flac" for i in range(1, N + 1)]
    require(
        set(expected)
        == {*names, "input.json", "review-only.json", "coverage.json", "double-listen.json"}
        and {f.name for f in PANEL.iterdir()} == {*expected, "panel.lock.json"},
        "Unexpected panel material",
    )
    for name, h in expected.items():
        path = PANEL / name
        require(not path.is_symlink() and trial.sha(path) == h, "Changed panel file")
    src, gold = read(PANEL / "input.json"), read(REFERENCES)
    require(
        gold["inventory_sha256"] == anchor["inventory_sha256"] and gold["count"] == N,
        "Different prior inventory",
    )
    require(
        [t["file"] for t in src["turns"]] == [c["file"] for c in gold["clips"]] == names, "Order changed"
    )
    for key in ("id", "speaker", "document", "source_sha256", "sha256", "rendered_pcm_sha256"):
        require(
            len({c[key] for c in gold["clips"] if c.get(key)}) == N,
            "Repeated or absent source identifier",
        )
    for t, c in zip(src["turns"], gold["clips"], strict=True):
        require(
            set(t) == {"file", "notes", "text", "end_ms"}
            and c["sha256"] == expected[t["file"]]
            and t["end_ms"] == c["end_marks_ms"][0]
            and t["notes"].strip() == t["notes"]
            and 120 <= len(t["notes"]) <= 600
            and "\0" not in t["notes"]
            and t["text"].strip(),
            "Invalid caller",
        )
    hashes = [expected[n] for n in names]
    rule = "voice-review-v1|"
    chosen = sorted(hashes, key=lambda h: hashlib.sha256((rule + h).encode()).digest())[:5]
    require(
        read(PANEL / "double-listen.json") == {"rule": rule, "units": chosen}
        and set(chosen) == study_report.duplicate_sample(hashes),
        "Different second listener units",
    )
    return lock, src, chosen


def check_annotations(src, bounds, annotated, marks):
    with marks.open(newline="") as stream:
        reader = csv.DictReader(stream)
        require(
            reader.fieldnames == ["file", "earliest_ms", "central_ms", "latest_ms", "reason"],
            "Wrong mark columns",
        )
        evidence = list(reader)
    require(
        bounds["original"] == trial.sha(PANEL / "input.json") and bounds["marks"] == trial.sha(marks),
        "Wrong annotation evidence",
    )
    require(list(annotated) == list(src) == ["turns"], "Unexpected caller context")
    for turn, label, b, r in zip(
        src["turns"], annotated["turns"], bounds["clips"], evidence, strict=True
    ):
        require(
            None not in r and None not in r.values() and r["reason"].strip(), "Missing annotation reason"
        )
        low, center, high = [float(r[key + "_ms"]) for key in ("earliest", "central", "latest")]
        require(
            turn["file"] == label["file"] == r["file"] == b["file"]
            and label == dict(turn, end_ms=center)
            and (low, center, high) == (b["low"], b["central"], b["high"])
            and round(low * 48) < round(high * 48),
            "Changed input or timing marks",
        )
        raw = turn["end_ms"]
        require(
            b["automatic"] == raw and b["raw"] == (center if raw is None else raw), "Detection changed"
        )


def schedule_for(anchor):
    lock, src, chosen = panel_identity(anchor)
    require(
        trial.sha(CALLER / "input.json") == trial.sha(PANEL / "input.json"), "Source manifest changed"
    )
    check_annotations(src, read(BOUNDS), read(MANIFEST), HOME / "marks.csv")
    evidence = study_guard.assessment(MANIFEST, BOUNDS, REFERENCES)
    args, _ = configs(lock["spec"])
    scenario, cfg, body = paired.prepare(args)
    now, _, _ = commitment(lock["spec"], body["plans"])
    require(
        encode(now) == encode(lock) and body["order"] == lock["order"],
        "Changed design, code, settings, models or order",
    )
    require(trial.sha(OUT / "methods.zip") == now["methods_sha256"], "Changed method archive")
    body.update(
        independent=STUDY,
        links=anchor,
        evidence=evidence,
        second_units=chosen,
        binaries=lock["binaries"],
        source_sha256=lock["source_sha256"],
        methods_sha256=lock["methods_sha256"],
        spec=lock["spec"],
    )
    seal.verify(OUT, body)
    seal.verify_evaluator(OUT)
    return scenario, cfg, body


def bind(args):
    anchor = dict(
        design_sha256=args.design_sha, inventory_sha256=args.inventory_sha, panel_sha256=args.panel_sha
    )
    _, src, _ = panel_identity(anchor)
    CALLER.mkdir(mode=0o700)
    for name in ["input.json", *(t["file"] for t in src["turns"])]:
        create(CALLER / name, (PANEL / name).read_bytes())
    bounds = annotations.apply_labels(CALLER / "input.json", HOME / "marks.csv", MANIFEST)
    for item in bounds["clips"]:
        item["automatic"] = item["raw"]
        if item["automatic"] is None:
            # Required numeric field for assessment. The raw sensitivity later
            # counts absent detectors as failures, never as manual hits.
            item["raw"] = item["central"]
    create(BOUNDS, encode(bounds))
    scenario, cfg, body = schedule_for(anchor)
    for c in cfg.values():
        c.out.mkdir(mode=0o700)
        trial.Journal(c, scenario)
    return dict(schedule_sha256=create(SCHEDULE, encode(body)), offers=len(body["order"]))


def verify(schedule_sha):
    body = read(SCHEDULE, schedule_sha)
    scenario, cfg, current = schedule_for(body["links"])
    require(encode(body) == encode(current), "Different schedule")
    return scenario, cfg, body


def events_at(path):
    return [decode(line) for line in path.read_bytes().splitlines()] if path.exists() else []


def totals():
    require(LEDGER.is_file() and not LEDGER.is_symlink(), "Missing original cloud meter")
    amounts = paired.totals()
    require(
        amounts.keys() == CAPS.keys()
        and all(type(v) is int and 0 <= v < CAPS[k] for k, v in amounts.items()),
        "Unexpected ledger or provider cap reached",
    )
    return amounts


def ledger_delta(before, after):
    require(before.keys() == after.keys() == CAPS.keys(), "Incomplete provider totals")
    for p in CAPS:
        require(
            type(before[p]) is int and type(after[p]) is int and 0 <= before[p] <= after[p] < CAPS[p],
            "Invalid provider amount",
        )
    return {p: after[p] - before[p] for p in CAPS}


def windows(body, history, digest, *, complete):
    order = body["order"]
    costs = outcomes.receipt_windows(order, history, digest)
    starts = []
    previous = None
    last_stamp = 0
    for row in history:
        require(
            type(row.get("stamp_ns")) is int and row["stamp_ns"] >= last_stamp,
            "Disordered controller events",
        )
        last_stamp = row["stamp_ns"]
        if row["state"] == "start":
            starts.append(row)
            before = row["before"]
            ledger_delta(before, before)
            if previous is not None:
                require(previous == before, "Unrelated ledger activity between calls")
            previous = None
        else:
            previous = row["after"]
            require(row["ledger_delta"] == ledger_delta(before, previous), "Unreconciled global receipt")
    if complete:
        require(len(starts) == len(order), "Unattempted offers remain")
    return starts, costs


def check_attempts(arm, log, history):
    starts = [e["label"] for e in history if e["arm"] == arm and e["state"] == "start"]
    ends = {e["label"]: e["state"] for e in history if e["arm"] == arm and e["state"] != "start"}
    begin = {e["label"]: e["stamp_ns"] for e in history if e["arm"] == arm and e["state"] == "start"}
    finish = {e["label"]: e["stamp_ns"] for e in history if e["arm"] == arm and e["state"] != "start"}
    sequence, seen = [], defaultdict(list)
    require(log and log[0]["state"] == "planned", "Missing initial plan record")
    last_stamp = log[0]["stamp_ns"]
    for row in log[1:]:
        require(
            type(row.get("stamp_ns")) is int and row["stamp_ns"] >= last_stamp, "Disordered attempt log"
        )
        last_stamp = row["stamp_ns"]
        kind, label = row["state"], row.get("label")
        if kind in {"finished", "resume", "interrupted"}:
            require(label is None, "Unexpected annotated transition")
            continue
        if kind == "setup_failed":
            label = row["offered"]
        require(
            kind in {"setup_failed", "started", "recorded", "failed", "incomplete_files"}
            and label in starts,
            "Unexpected nested attempt",
        )
        require(
            begin[label] <= last_stamp <= finish.get(label, math.inf),
            "Attempt outside its controller window",
        )
        if kind in {"started", "setup_failed"}:
            sequence.append(label)
        seen[label].append(kind)
    require(
        sequence == [s for s in starts if s in sequence], "Nested offer order or multiplicity changed"
    )
    for label in starts:
        states = seen[label]
        if ends.get(label) == "recorded":
            require(states == ["started", "recorded"], "Missing attempt for recorded offer")
        elif ends.get(label) == "failed":
            require(
                states
                in (
                    ["setup_failed"],
                    ["started", "failed"],
                    ["started", "incomplete_files", "failed"],
                    ["started", "recorded"],
                ),
                "Missing failure evidence",
            )
        else:
            # A crash can interrupt any prefix. It cannot authorize another try.
            require(
                states
                in (
                    [],
                    ["setup_failed"],
                    ["started"],
                    ["started", "recorded"],
                    ["started", "failed"],
                    ["started", "incomplete_files"],
                    ["started", "incomplete_files", "failed"],
                ),
                "Invalid interrupted attempt",
            )


def paths(body):
    return {a: OUT / (OUT.name + "-" + a) for a in body["spec"]["arms"]}


def history_digest(body, digest, *, complete=True):
    history = events_at(BLOCKS)
    starts, _ = windows(body, history, digest, complete=complete)
    nested = {}
    for arm, folder in paths(body).items():
        plan, log = trial.load_plan(folder)
        require(encode(plan) == encode(body["plans"][arm]), "Different nested plan")
        check_attempts(arm, log, history)
        nested[arm] = trial.sha(folder / ".trial/attempts.jsonl")
    return starts, dict(schedule=digest, blocks=trial.sha(BLOCKS) if history else None, journals=nested)


def observed(data, plan):
    """In addition to adjudication, verify actual transport, binary identity and requested voice."""
    from workers.cloud import CLOUD_STT
    from workers.hybrid import SPEAKER

    s = plan["settings"]
    study_guard.verify_runtime(data, s)
    v, events = data["variant"], data["events"]
    cfg, network = events[0], data["network"]
    local, overlap = s["strategy"] == "local-voice", s["strategy"] == "overlap"
    require(
        cfg["models"]
        == [
            CLOUD_STT if overlap else STT_MODEL,
            PROFILES[s["answer_profile"]][0],
            SPEAKER if local else TTS_MODEL,
        ]
        and cfg["voice"] == ("default" if local else VOICE)
        and cfg["stt_url"] == STT_URL
        and cfg["pcm"] is True
        and cfg["cloud"] is True,
        "Different runtime model",
    )
    require(
        data["rate"] == 48000
        and network["chromium"]
        and len(network["inbound"]) == 2
        and [e.get("packet_ms") for e in events if e["event"] == "pcm_uplink"] == [10]
        and sum(e["event"] == "stt_connected" for e in events) == 1,
        "Unverified browser route",
    )
    require(
        v["engine_sha256"] == plan["sources"]["workers/cloud.py"]
        and v["tiers_sha256"] == plan["sources"]["workers/tiers.py"],
        "Different worker revision",
    )
    if not overlap:
        require(
            v["implementation"]
            and all(plan["sources"].get("workers/" + k) == h for k, h in v["implementation"].items()),
            "Different experiment implementation",
        )


def evidence(body, digest, audited):
    starts, proof = history_digest(body, digest)
    require(len(starts) == 4 * N, "Expected 96 scheduled attempts")
    recordings = {}
    for arm, folder in paths(body).items():
        for item in outcomes.rows(folder, MANIFEST, bounds=BOUNDS):
            if item["recorded"]:
                file = folder / (item["label"] + ".json")
                observed(read(file), body["plans"][arm])
                if audited:
                    require(item["audited"], "Missing return transcription")
                    recordings[item["uid"]] = trial.sha(file.with_suffix(".audit.json"))
                else:
                    recordings[item["uid"]] = trial.sha(file)
    proof["recordings"] = recordings
    if audited:
        proof["audit_journal"] = trial.sha(RUN / "audit.jsonl") if recordings else None
    return proof


def close_series(body, digest):
    proof = evidence(body, digest, False)
    return dict(
        calls_sha256=create(RUN / "calls.lock.json", encode(proof)), recorded=len(proof["recordings"])
    )


async def collect(args, body, scenario, cfg):
    require(not (RUN / "calls.lock.json").exists(), "Trial already finished")
    starts, _ = history_digest(body, args.schedule_sha, complete=False)
    require(
        bool(starts) == args.resume, "Exactly one initial collection. Use --resume only after starts."
    )
    journals = {}
    for arm, c in cfg.items():
        c.resume = True
        journals[arm] = trial.Journal(c, scenario)
    done = paired.past(BLOCKS, journals, body["order"], args.schedule_sha)
    count = len(body["order"])
    consecutive = 0
    for index, entry in enumerate(body["order"], 1):
        arm, label = entry["arm"], entry["label"]
        if (arm, label) in done:
            continue
        verify(args.schedule_sha)
        history_digest(body, args.schedule_sha, complete=False)
        j = journals[arm]
        worker, _, number = label.partition("-")
        task = argparse.Namespace(
            **dict(vars(cfg[arm]), worker=[worker], only=int(number), resume=False)
        )
        key = dict(index=index, label=label, arm=arm, schedule=args.schedule_sha)
        print(index, count, arm, worker, flush=True)
        before = totals()
        previous = events_at(BLOCKS)
        if previous and previous[-1]["state"] != "start":
            require(before == previous[-1]["after"], "Unexpected interleaved provider traffic")
        # Preserve at least one billed minute for each remaining recognition and each audit.
        dg_minutes = count + sum(3 if b["arm"] == "overlap" else 1 for b in body["order"][index - 1 :])
        require(
            before["deepgram"] + dg_minutes * 20000 < CAPS["deepgram"],
            "Insufficient recognition and audit margin",
        )
        start = time.monotonic()
        paired.mark(BLOCKS, state="start", before=before, **key)
        state = "failed"
        try:
            with redirect_stdout(io.StringIO()):
                await device._run(task, device.RATE, device.browser_call, j)
            state = "recorded"
            consecutive = 0
        except BaseException as e:
            if not j.label and not (task.out / (label + ".json")).exists():
                j.mark("setup_failed", offered=label, kind=type(e).__name__)
            j.failed(e)
            consecutive += 1
            if (
                not isinstance(e, Exception)
                or consecutive >= 2
                or any(
                    word in str(e).lower()
                    for word in ("credit", "quota", "spending limit", "auth", "provider configuration")
                )
            ):
                raise
        finally:
            after = totals()
            paired.mark(
                BLOCKS,
                state=state,
                elapsed=round(time.monotonic() - start, 3),
                after=after,
                ledger_delta=ledger_delta(before, after),
                **key,
            )
            try:
                verify(args.schedule_sha)
                history_digest(body, args.schedule_sha, complete=False)
                if state == "recorded":
                    observed(read(task.out / (label + ".json")), body["plans"][arm])
            except Exception:
                j.mark("inputs_changed")
                raise
    for j in journals.values():
        j.mark("finished")
    return close_series(body, args.schedule_sha)


AUDITS = RUN / "audit.jsonl"


def check_calls(args, body):
    old = read(RUN / "calls.lock.json", args.calls_sha)
    require(evidence(body, args.schedule_sha, False) == old, "Changed recordings or journals")


async def audit(args, body):
    require(not (RUN / "audit.lock.json").exists(), "Transcripts already complete")
    check_calls(args, body)
    require(AUDITS.exists() == args.resume, "Use --resume only for incomplete audit")
    # Verify posted transcripts before any new charge, including on resume.
    audit_cost()
    latest = {e["file"]: e["state"] for e in events_at(AUDITS)}
    for file in cloud_review.journal_paths(paths(body).values(), MANIFEST):
        name = file.relative_to(OUT.resolve()).as_posix()
        out = file.with_suffix(".audit.json")
        data, reply = cloud_review.check(file, MANIFEST)
        if out.exists():
            require(
                latest.get(name) in {"start", "posted"} and outcomes.audit(file, reply) is not None,
                "Unregistered transcript",
            )
            continue
        require(latest.get(name) != "posted", "Missing completed transcript")
        expected = 20000 * math.ceil(len(reply) / (60 * data["rate"]))
        before = totals()
        require(before["deepgram"] + expected < CAPS["deepgram"], "Insufficient audit headroom")
        paired.mark(AUDITS, state="start", file=name, before=before, expected=expected)
        state = "failed"
        try:
            await cloud_review.transcribe(file, data, reply, audit=True)
            state = "posted"
        finally:
            after = totals()
            change = ledger_delta(before, after)
            paired.mark(
                AUDITS,
                state=state,
                file=name,
                after=after,
                ledger_delta=change,
                transcript=trial.sha(out) if out.is_file() else None,
            )
            require(
                change == dict(deepgram=expected, openai=0, elevenlabs=0)
                or state == "failed"
                and not any(change.values()),
                "Unexpected audit charge",
            )
    verify(args.schedule_sha)
    check_calls(args, body)
    audit_cost()
    proof = evidence(body, args.schedule_sha, True)
    proof.update(calls_sha256=args.calls_sha)
    return dict(
        audit_sha256=create(RUN / "audit.lock.json", encode(proof)), audited=len(proof["recordings"])
    )


def audit_cost():
    charged, verified = 0, True
    pending = previous = None
    posted = set()
    for event in events_at(AUDITS):
        if event["state"] == "start":
            require(event["file"] not in posted, "Repeated completed audit")
            if pending is not None or (previous is not None and previous != event["before"]):
                verified = False
            pending = event
            continue
        require(
            pending and event["file"] == pending["file"] and event["state"] in {"posted", "failed"},
            "Orphan audit",
        )
        actual = ledger_delta(pending["before"], event["after"])
        require(
            event["ledger_delta"] == actual
            and (
                actual == dict(deepgram=pending["expected"], openai=0, elevenlabs=0)
                or event["state"] == "failed"
                and not any(actual.values())
            ),
            "Audit receipts changed",
        )
        require(bool(event["transcript"]) == (event["state"] == "posted"), "Unbound audit transcript")
        if event["transcript"]:
            path = (OUT / event["file"]).with_suffix(".audit.json")
            require(
                path.resolve().is_relative_to(OUT.resolve()) and trial.sha(path) == event["transcript"],
                "Different review",
            )
            posted.add(event["file"])
        previous = event["after"]
        charged += actual["deepgram"]
        pending = None
    return charged if verified and pending is None else None


def check_audits(args, body):
    record = read(RUN / "audit.lock.json", args.audit_sha)
    require(record["calls_sha256"] == args.calls_sha, "Different call set")
    check_calls(args, body)
    require(
        record == dict(evidence(body, args.schedule_sha, True), calls_sha256=args.calls_sha),
        "Audit evidence changed",
    )
    return audit_cost()


UNSET = object()


def support(group, *, expected=UNSET):
    verified = expected is not None and all(
        r.get("cost_verified") and "incomplete_block" not in r["failures"] for r in group
    )
    prices = {k: sum(r["ledger_delta"][k] for r in group) for k in CAPS} if verified else None
    if expected is not UNSET:
        require(expected == prices, "Different receipt totals")
    result = study_report.block_summary(group, prices)
    peak = [r["controller"]["peak_delay_ms"] for r in group if r.get("controller")]
    loads = [
        r["controller"]["load"][0][1] for r in group if r.get("controller") and r["controller"]["load"]
    ]
    result.update(
        median_start_load=statistics.median(loads) if loads else None,
        median_peak_callback_delay_ms=statistics.median(peak) if peak else None,
        raw_unavailable=sum(r["automatic"] is None for r in group),
    )
    return result


def summarize(groups, costs):
    control, candidate = groups
    stats = {}
    fields = (
        *study_report.FIELDS,
        *study_report.GRADES,
        *study_report.STRICT_FIELDS,
        "first_review_success",
        "first_review_correct",
    )
    for arm, group in groups.items():
        stats[arm] = dict(
            all=support(group, expected=costs[arm]),
            by_worker={w: support([r for r in group if r["worker"] == w]) for w in WORKERS},
        )
    comparisons = {}
    for worker in (None, *WORKERS):
        baseline, new = [
            [r for r in group if worker is None or r["worker"] == worker] for group in groups.values()
        ]
        comparisons[worker or "pooled"] = {
            f: outcomes.paired(baseline, new, field=f, seed=8316)
            for f in (fields if worker is None else ("success", "correct", *study_report.GRADES))
        }
    return dict(
        arms=stats,
        control=control,
        candidate=candidate,
        candidate_minus_control=comparisons,
        no_higher_cost_per_success=study_report.no_higher_cost(
            stats[control]["all"], stats[candidate]["all"]
        ),
    )


def withdrawn_release(trace):
    """Detect a stale phrase even when the request and answer strings still agree."""
    ended = revoked = False
    for event in trace:
        kind = event["event"]
        if kind == "flux_trigger":
            ended, revoked = True, False
        elif ended and kind in {
            "endpoint_abandoned",
            "continuation",
            "speech_start",
            "control_stop",
            "resumed",
        }:
            revoked = True
        elif revoked and kind == "release":
            return True
    return False


def check_mic(path, clip, row):
    """Require an intact simulated request and agreement of both alignment offsets."""
    import soundfile as sf

    start = row["caller_start"]
    stop = start + len(clip)
    with sf.SoundFile(path) as stream:
        if (
            stream.samplerate != 48000
            or stream.channels != 2
            or stream.subtype != "PCM_16"
            or start < 0
            or stop > len(stream)
        ):
            return False
        mic = stream.read(dtype="int16")[:, 0]
    (detail,), outside = verify_clips(mic, [clip], [start])
    row.update(detail, mic_outside=outside)
    return not row["mic_changed"] and not outside and row["drift_samples"] == 0


def score(args, body, audit_micros):
    first, second = REVIEWS / "graded.csv", DUPLICATE / "graded.csv"
    folders = paths(body)
    study_guard.check_listeners(body, folders.values(), MANIFEST, first, second, BOUNDS, REFERENCES)
    events = events_at(BLOCKS)
    _, totals_by_arm = windows(body, events, args.schedule_sha, complete=True)
    costs = dict(totals_by_arm)
    automatic = {b["file"]: b["automatic"] for b in read(BOUNDS)["clips"]}
    clips = device.read_inputs(MANIFEST, 48000)[1]
    items = []
    for arm, folder in folders.items():
        group = list(outcomes.rows(folder, MANIFEST, bounds=BOUNDS))
        require(len(group) == 2 * N, "Incomplete denominator")
        study_guard.enrich(group, folder, MANIFEST, events, arm, costs, body["plans"][arm]["settings"])
        for r in group:
            r.update(arm=arm, automatic=automatic[r["file"]])
            if r["recorded"]:
                data = read(folder / (r["label"] + ".json"))
                if body["plans"][arm]["settings"]["strategy"] in ADAPTIVE_STRATEGIES:
                    study_guard.check_submission(r, data["events"])
                if withdrawn_release(data["events"]):
                    r["failures"].append("withdrawn_release")
                intact = check_mic(folder / (r["label"] + ".flac"), clips[r["index"] - 1], r)
                if (
                    not intact
                    or data["network"]["gaps"]
                    or any(e["event"] == "packet_gap" for e in data["events"])
                ):
                    r["aligned"] = False
                    r["failures"].append("damaged_audio")
        items.extend(group)
    rows, agreement = study_report.grades(
        items, study_report.read_reviews(first), study_report.read_reviews(second)
    )
    require(
        set(agreement["duplicate_units"]) == set(body["second_units"]), "Changed duplicate selection"
    )
    for row in rows:
        if row["automatic"] is None:
            row["original_success"] = False
    report = summarize({arm: [r for r in rows if r["arm"] == arm] for arm in folders}, costs)
    report.update(
        independent=STUDY,
        agreement=agreement,
        schedule_sha256=args.schedule_sha,
        calls_sha256=args.calls_sha,
        audit_sha256=args.audit_sha,
        global_ledger_windows=totals_by_arm,
        deepgram_audit_micros=audit_micros,
        primary_review=trial.sha(first),
        duplicate_review=trial.sha(second),
        evidence=body["evidence"],
        source_sha256=body["source_sha256"],
        methods_sha256=body["methods_sha256"],
        **body["links"],
    )
    folder = RUN / "report"
    folder.mkdir(mode=0o700)
    return dict(
        turns_sha256=create(folder / "turns.json", encode(rows)),
        summary_sha256=create(folder / "summary.json", encode(report)),
        paired=report["candidate_minus_control"]["pooled"]["success"],
    )


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    spec = sub.add_parser("design")
    for key in ("control", "candidate"):
        spec.add_argument("--" + key, choices=paired.ARMS, required=True)
    spec.add_argument("--preview-asr", choices=PREVIEW_ASR, required=True)
    spec.add_argument("--max-drafts", choices=range(1, 9), type=int)
    registration = sub.add_parser("bind")
    for field in ("design", "inventory", "panel"):
        registration.add_argument("--" + field + "-sha", required=True)
    for stage in ("verify", "collect", "audit", "packets", "score"):
        action = sub.add_parser(stage)
        action.add_argument("--schedule-sha", required=True)
        if stage in ("collect", "audit"):
            action.add_argument("--paid", action="store_true", required=True)
            action.add_argument("--resume", action="store_true")
        if stage in ("audit", "packets", "score"):
            action.add_argument("--calls-sha", required=True)
        if stage in ("packets", "score"):
            action.add_argument("--audit-sha", required=True)
    return parser.parse_args()


def main(args):
    require(
        SOURCE == ROOT / "bench/transfer_trial.py" and Path.cwd() == ROOT,
        "Install the reviewed controller in bench",
    )
    if args.action == "design":
        return design(args)
    if args.action == "bind":
        return bind(args)
    if args.action in {"collect", "audit"}:
        require(args.paid, "Explicit paid authorization required")
        with paired.controller_lock(LEDGER.parent):
            scenario, cfg, body = verify(args.schedule_sha)
            if args.action == "collect":
                return asyncio.run(collect(args, body, scenario, cfg))
            return asyncio.run(audit(args, body))
    _, _, body = verify(args.schedule_sha)
    if args.action == "verify":
        starts, _ = history_digest(body, args.schedule_sha, complete=False)
        return dict(offers=len(body["order"]), starts=len(starts), schedule_sha256=args.schedule_sha)
    amount = check_audits(args, body)
    if args.action == "packets":
        return dict(
            clips=listening.export(
                MANIFEST,
                paths(body).values(),
                REVIEWS,
                bounds=BOUNDS,
                references=REFERENCES,
                duplicate=DUPLICATE,
            )
        )
    require(args.action == "score", "Unknown command")
    return score(args, body, amount)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        print(json.dumps(main(cli())))
    except Exception as exc:
        # Avoid echoing caught caller text, file contents or remote failures.
        tb = exc.__traceback__
        while tb.tb_next:
            tb = tb.tb_next
        print(
            "Stopped",
            str(exc) if tb.tb_frame.f_code is require.__code__ else type(exc).__name__,
            "line",
            tb.tb_lineno,
            file=sys.stderr,
        )
        sys.exit(2)
