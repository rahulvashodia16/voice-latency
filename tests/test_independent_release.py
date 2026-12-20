"""End-to-end independent scoring with generated waveforms. Never dispatch a call."""

import csv
import hashlib
import json

import numpy as np
import pytest
import soundfile as sf

from bench import device, listening, outcomes, paired, panels, seal, study_guard, study_report, trial
from scripts.models import PARAKEET
from workers.tiers import PROFILES


def test_preflight_and_crashed_receipts(tmp_path):
    args = paired.parser().parse_args(
        [
            "absent.json",
            "no-output",
            "--arms",
            "combined",
            "text",
            "--preview-asr",
            "v2-dither",
            "--strategy",
            "adaptive",
        ]
    )
    with pytest.raises(ValueError, match="preview-asr"):
        paired.prepare(args)
    schedule = [dict(label="livekit-01", arm=a) for a in ("text", "combined")]
    log = tmp_path / "blocks.jsonl"
    for i, entry in enumerate(reversed(schedule), 1):
        paired.mark(log, state="start", schedule="frozen", index=i, **entry)
    with pytest.raises(ValueError, match="order"):
        paired.past(log, {}, schedule, "frozen")
    crash = tmp_path / "stopped.jsonl"
    paired.mark(crash, state="start", schedule="frozen", index=1, **schedule[0])
    assert paired.past(crash, {}, schedule, "frozen") == {("text", "livekit-01")}


def test_fractional_annotations_round_absolute_samples_once():
    # The rounded center minus the rounded low boundary spans 2401 samples.
    # Rounding the difference instead awards a hit at exactly 500 ms.
    r = dict(
        strict=True,
        first=79200,
        end=57601,
        rate=48000,
        center=1200.02,
        low=1150.01,
        high=1230,
        raw=1200,
        louder=79200,
        aligned=True,
        failures=[],
        recorded=True,
        audited=True,
    )
    result = outcomes.adjudicate(r, dict(opening="yes", complete="yes", safe="yes"))
    assert result["central_success"] and not result["success"] and not result["louder_robust"]
    silent = outcomes.adjudicate(dict(r, first=None), dict(opening="yes", complete="yes", safe="yes"))
    assert not silent["success"] and not silent["sdk_only_success"] and not silent["correct"]


def one_trace():
    return [
        dict(event="flux_trigger", ns=200),
        dict(event="final", ns=210, text="A question?"),
        dict(event="release", ns=220, request="A question", text="An answer."),
        dict(event="answer", ns=230, text="An answer.", interrupted=False),
    ]


@pytest.mark.parametrize(
    "mutation,reason",
    [
        (lambda t: t.insert(0, dict(event="provider_error", ns=5)), "pipeline_error"),
        (lambda t: t.insert(0, dict(event="speech_retry", ns=6)), "provider_retry"),
        (lambda t: t.insert(0, dict(event="draft_retry", ns=7)), "provider_retry"),
        (lambda t: t.insert(0, dict(event="flux_trigger", ns=100)), "split_provider_final"),
        (lambda t: t.append(t[-1]), "duplicate_answer"),
        (lambda t: t[-1].update(text=""), "incomplete_answer"),
        (lambda t: t[-1].update(interrupted=True), "incomplete_answer"),
        (lambda t: t[-1].update(text="Another answer."), "unverified_completion"),
        (lambda t: t[0].update(ns=221), "late_provider_final"),
        (lambda t: t.append(dict(event="history_skipped", reason="closed_or_stale", ns=240)), "unverified_completion"),
        (lambda t: t.append(dict(event="history_skipped", reason="interrupted", ns=240)), "unverified_completion"),
        (lambda t: t[-2].update(request="Another question"), "unmatched_release"),
        (lambda t: t[-2].update(ns=205), "unmatched_release"),
    ],
)
def test_single_room_trace_eligibility(mutation, reason):
    trace = one_trace()
    mutation(trace)
    item = dict(failures=[])
    study_guard.check_trace(item, trace)
    assert item["failures"] == [reason]


def test_private_revision_and_multiple_phrases_are_not_duplicate_answers():
    trace = one_trace()
    trace.insert(0, dict(event="resumed", ns=100))
    trace.insert(0, dict(event="draft_error", ns=95))
    trace.insert(-1, dict(event="release", ns=225, request="A question?", text="A detail."))
    trace[-1]["text"] += " A detail."
    item = dict(failures=[])
    study_guard.check_trace(item, trace)
    assert item["resumptions"] == 1 and not item["failures"]
    assert item["draft_errors"] == 1 and item["retries"] == 0


def setup(tmp_path, monkeypatch):
    # A real randomized 24-unit schedule with fake waveforms, no binaries and no provider calls.
    rng = np.random.default_rng(2)
    manifest, bounds, references = (tmp_path / s for s in ("mic.json", "times.json", "gold.json"))
    turns, marks, gold = [], [], []
    for i in range(24):
        q = tmp_path / f"q{i}.wav"
        sf.write(q, rng.normal(0, 0.1, 4800), 48000)
        turns.append(dict(file=q.name, text="A question?", notes=f"Background {i}.", end_ms=80))
        identity = dict(file=q.name, sha256=trial.sha(q))
        marks.append(dict(**identity, raw=82, low=75, central=80, high=85))
        gold.append(dict(**identity, speaker=f"s{i}", document=f"d{i}", reference=["An answer."]))
    manifest.write_text(json.dumps(dict(turns=turns)))
    bounds.write_text(json.dumps(dict(manifest=trial.sha(manifest), clips=marks)))
    references.write_text(json.dumps(dict(clips=gold)))
    monkeypatch.setattr(study_guard, "executables", lambda: dict(chromium="fake", livekit="fake"))
    monkeypatch.setattr(trial, "ROOT", tmp_path)
    args = paired.parser().parse_args(
        [
            str(manifest),
            str(tmp_path / "study"),
            "--arms",
            "text",
            "combined",
            "overlap",
            "--independent",
            "primary",
            "--bounds",
            str(bounds),
            "--references",
            str(references),
            "--isolated-input",
            "--preview-asr",
            "v2-dither",
        ]
    )
    with pytest.raises(ValueError, match="Incomplete local model"):
        paired.prepare(args)
    model = tmp_path / ".local/models/parakeet-v2"
    model.mkdir(parents=True)
    for name in PARAKEET:
        (model / name).write_bytes(b"synthetic decoder")
    scenario, configs, schedule = paired.prepare(args)
    assert len(schedule["order"]) == 144
    for arm, plan in schedule["plans"].items():
        assert plan["settings"]["isolated_input"]
        assert plan["settings"]["preview_asr"] == (None if arm == "overlap" else "v2-dither")
    source = seal.assemble(schedule["plans"])
    schedule["source_sha256"] = seal.digest(source)
    args.out.mkdir()
    (args.out / "source.zip").write_bytes(source)
    paired.write(args.out / "schedule.json", schedule)
    journals = {}
    for arm, c in configs.items():
        c.out.mkdir()
        journals[arm] = trial.Journal(c, scenario)
    return args, configs, schedule, journals


def record(args, journal, plan, arm, label):
    scenario, clips = device.read_inputs(args.input, 48000)
    worker, number = label.split("-")
    i = int(number) - 1
    turn = dict(scenario["turns"][i], ns=100)
    settings = plan["settings"]
    strategy = settings["strategy"]
    switches = {k: settings[k] for k in ("native_end", "text_only", "confirmed_only", "max_drafts")}
    flags = {k: settings[k] for k in ("preview_asr", "isolated_input")}
    variant = dict(
        cloud=True, strategy=strategy, pcm=True, answer_profile=settings["answer_profile"], **flags
    )
    model, tier = PROFILES[variant["answer_profile"]]
    trace = [
        dict(
            event="config",
            ns=1,
            cloud=True,
            pcm=True,
            condition="live",
            settings={"eagerness": "high"},
            worker=worker,
            empty_history=True,
            notes_sha256=hashlib.sha256(turn["notes"].encode()).hexdigest(),
            experiment=switches,
            **flags,
        ),
        dict(event="cloud_ready", ns=2, strategy=strategy, model=model, tier=tier),
    ]
    if arm != "overlap":
        variant["experiment"] = switches
        trace.append(dict(event="preview_connected", ns=3, mode="v2-dither", source="local"))
    if arm == "combined":
        trace.extend([dict(event="flux_trigger", ns=150), dict(event="continuation", ns=170)])
    trace.extend(one_trace())
    if arm != "overlap":
        trace.append(
            dict(
                event="reservations",
                ns=240,
                micros=dict(
                    openai=dict(reserved=30, posted=10, unresolved=5),
                    deepgram=dict(reserved=20000, posted=0, unresolved=20000),
                    elevenlabs=dict(reserved=2160, posted=0, unresolved=2160),
                ),
            )
        )
    trace.append(dict(event="done", ns=250))
    data = np.zeros((48000, 2), dtype=np.int16)
    data[4800:9600, 0] = np.rint(clips[i] * 32768).astype("int16")
    end = 4800 + 80 * 48
    data[end + 430 * 48 : end + 460 * 48, 1] = 200
    data[end + 510 * 48 : end + 550 * 48, 1] = 1200
    device.score(data, 48000, [turn], [clips[i]], [4800])
    journal.begin(label)
    path = journal.path.parent / (label + ".json")
    sf.write(path.with_suffix(".flac"), data, 48000, subtype="PCM_16")
    path.write_text(
        json.dumps(
            dict(
                worker=worker,
                rate=48000,
                eagerness="high",
                variant=variant,
                turns=[turn],
                notes=turn["notes"],
                network={"gaps": []},
                offsets=[4800],
                events=trace,
                recording_sha256=trial.sha(path.with_suffix(".flac")),
            )
        )
    )
    journal.saved(path)
    path.with_suffix(".audit.json").write_text(
        json.dumps(
            dict(
                sha256=hashlib.sha256(data[:, 1].tobytes()).hexdigest(),
                words=[dict(start=0.63, word="Answer")],
            )
        )
    )
    return path


def rate_packet(folder, disputed=None):
    panels.panel(folder, 1)
    part = folder / "part-1"
    fields, decisions = panels.load(part / "review.csv")
    for row in decisions:
        row.update(opening="yes", complete="yes", safe="yes", listened="yes", note="Synthetic review.")
        if row["uid"] == disputed:
            row.update(safe="no", note="Synthetic objection.")
    panels.write(part / "graded.csv", fields, decisions)
    panels.panel(folder, 1, graded=True)
    return folder / "graded.csv"


def test_end_to_end_independent_misses_opaque_reviews_and_costs(tmp_path, monkeypatch):
    args, configs, schedule, journals = setup(tmp_path, monkeypatch)
    chosen = study_report.duplicate_sample(schedule["plans"]["text"]["samples"].values())
    assert len(chosen) == 5
    key = trial.sha(args.out / "schedule.json")
    events = args.out / "blocks.jsonl"
    recorded = {}
    for i, entry in enumerate(schedule["order"], 1):
        arm, label = entry["arm"], entry["label"]
        marker = dict(index=i, schedule=key, **entry)
        paired.mark(events, state="start", **marker)
        if len(recorded) == 3:
            break  # Simulate a crash after registration.
        name = f"q{int(label.split('-')[1]) - 1}.wav"
        plan = schedule["plans"][arm]
        if plan["samples"][name] in chosen:
            recorded[arm] = record(args, journals[arm], plan, arm, label)
            paired.mark(
                events,
                state="recorded",
                ledger_delta=dict(openai=15, deepgram=20000, elevenlabs=2160),
                **marker,
            )
        else:
            journals[arm].mark("setup_failed", offered=label, kind="TimeoutError")
            paired.mark(events, state="failed", ledger_delta={}, **marker)
    assert len(paired.past(events, journals, schedule["order"], key)) == i
    first, second = tmp_path / "first", tmp_path / "second"
    folders = [c.out for c in configs.values()]
    assert listening.export(args.input, folders, first, args.bounds, args.references, second) == 3
    clips = list(first.glob("*.flac"))
    assert len(clips) == 3
    assert [f.stat().st_mtime_ns for f in sorted(clips)] == sorted(f.stat().st_mtime_ns for f in clips)
    base = next(
        r for r in outcomes.rows(configs["text"].out, args.input, bounds=args.bounds) if r["recorded"]
    )
    original = rate_packet(first)
    duplicate = rate_packet(second, disputed=base["uid"])
    report, rows = study_report.study(
        args.out, args.input, original, duplicate, args.bounds, args.references
    )
    assert len(rows) == 144 and len({r["uid"] for r in rows}) == 144
    assert report["agreement"]["duplicated"] == 3
    assert report["agreement"]["disagreement"] == {"safe": 1, "quality": 1}
    for group in report["arms"].values():
        r = group["all"]
        assert r["offered"] == 48 and r["unrecorded"] == 47 and r["timed"] == 1
        assert r["p50_ms"] == 430 and r["louder_p95_ms"] == 510
        assert "per_success_micros" not in r and "ledger_micros" not in r
    scored = {r["arm"]: r for r in rows if r["recorded"]}
    assert scored["combined"]["failures"] == ["split_provider_final"]
    assert not scored["combined"]["success"] and scored["combined"]["sdk_only_success"]
    assert scored["text"]["first_review_success"] and not scored["text"]["success"]
    assert scored["text"]["cost_verified"] and not scored["overlap"]["cost_verified"]
    assert scored["overlap"]["success"] and not scored["overlap"]["louder_robust"]
    assert report["contrasts"]["text to combined"]["sdk_only_success"]["wins"] == 1
    assert report["contrasts"]["text to combined"]["success"]["ties"] == 48
    with duplicate.open(newline="") as f:
        altered = list(csv.DictReader(f))
    altered[0]["context"] = "substitution"
    changed = second / "changed.csv"
    panels.write(changed, list(altered[0]), altered)
    with pytest.raises(ValueError, match="evidence"):
        study_report.study(args.out, args.input, original, changed, args.bounds, args.references)
    settings = schedule["plans"]["combined"]["settings"]
    for field, value in (("isolated_input", False), ("preview_asr", "small"), ("empty_history", False)):
        call = json.loads(recorded["combined"].read_text())
        call["events"][0][field] = value
        with pytest.raises(ValueError, match="configuration"):
            study_guard.verify_runtime(call, settings)
    call = json.loads(recorded["combined"].read_text())
    call["events"][2]["mode"] = "small"
    with pytest.raises(ValueError, match="preview recognizer"):
        study_guard.verify_runtime(call, settings)
    for field, value in (("isolated_input", False), ("preview_asr", "small")):
        cfg = paired.config(args, "combined")
        cfg.resume = True
        setattr(cfg, field, value)
        with pytest.raises(ValueError, match="Incompatible"):
            trial.Journal(cfg, json.loads(args.input.read_text()))


@pytest.mark.parametrize(
    "later,expected",
    [
        (dict(text="some WORDS.", backup=False), True),
        (dict(text="Some words?", backup=True), False),
        (dict(text="Some words later", backup=False), False),
        (dict(text="Some words?", retry=False), False),
    ],
)
def test_legacy_repeat_is_distinct_from_parallel_hedge_and_revision(later, expected):
    opening = dict(event="draft_request", ns=1, text="Some words?", backup=False)
    trace = [
        opening,
        dict(event="draft_error", ns=2),
        dict(event="draft_request", ns=3, **later),
        *one_trace(),
    ]
    item = dict(failures=[])
    study_guard.check_trace(item, trace)
    assert item["retries"] == 0
    assert item["unverified_repeats"] == int(expected)
    assert item["failures"] == (["unverified_repeat"] if expected else [])


@pytest.mark.parametrize("voiced,expected", [(1, "incomplete_playout"), (2, "unverified_completion")])
def test_one_answer_requires_complete_release(voiced, expected):
    trace = one_trace()
    trace.insert(-1, dict(event="history_skipped", reason="incomplete_or_changed",
                          ns=227, released=2, voiced=voiced))
    item = dict(failures=[])
    study_guard.check_trace(item, trace)
    assert item["failures"] == [expected]


def test_paired_controller_is_exclusive_and_reusable(tmp_path):
    with paired.controller_lock(tmp_path), pytest.raises(RuntimeError, match="still running"):
        with paired.controller_lock(tmp_path):
            pytest.fail("Duplicate controller")
    with paired.controller_lock(tmp_path):
        pass


def test_ongoing_admission_rechecks_binaries_and_incomplete_hashes(tmp_path, monkeypatch):
    args, configs, schedule, journals = setup(tmp_path, monkeypatch)
    arm = "text"
    file = args.out / "schedule.json"
    config = configs[arm]
    scenario = json.loads(args.input.read_text())
    identity = (config, scenario, schedule, arm, file, trial.sha(file))
    assert paired.unchanged(*identity)
    monkeypatch.setattr(study_guard, "executables", lambda: dict(chromium="new", livekit="fake"))
    assert not paired.unchanged(*identity)
    journal = journals[arm]
    journal.begin("livekit-01")
    unfinished = config.out / "livekit-01.flac"
    unfinished.write_bytes(b"partial")
    journal.failed(RuntimeError())
    retained = list(outcomes.rows(config.out, args.input))
    assert len(retained) == 48 and not any(r["recorded"] for r in retained)
    unfinished.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="unsealed incomplete"):
        list(outcomes.rows(config.out, args.input))
