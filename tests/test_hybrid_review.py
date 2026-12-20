"""Controlled clocks, receipts and deliberate drift in local recognition comparisons."""

import hashlib

import pytest

from bench import hybrid_review as h


def fixture(arm):
    settings = dict(strategy=arm, pcm=True, isolated_input=True, separate=True, sip=False, preview_asr=None,
                    eagerness="high", answer_profile="luna-default",
                    native_end=False, text_only=False, confirmed_only=False, max_drafts=None)
    switches = {k: settings[k] for k in ("native_end", "text_only", "confirmed_only", "max_drafts")}
    name, pins = ("parakeet-v2", h.VERSIONS["v2"][1]) if arm == "hybrid-v2" else ("parakeet", h.PARAKEET)
    sources = {f".local/models/{name}/{k}": v for k, v in pins.items()}
    sources.update({f".local/models/phonon/{k}": v for k, v in h.PHONON.items()})
    deps = {n + ".py": n for n in ("recognize", "hybrid", "response_text", "adaptive")}
    sources.update({"workers/" + k: v for k, v in deps.items()})
    sources.update({"workers/cloud.py": "cloud", "workers/tiers.py": "tiers"})
    plan = dict(settings=settings, sources=sources, samples={"1.flac": "a"}, manifest="sample",
                calls={"livekit-01": [1], "pipecat-01": [1]})
    model, tier = h.PROFILES[settings["answer_profile"]]
    cfg = dict(event="config", condition="live", models=[h.recognizer_model(arm), model, h.SPEAKER],
               voice="default", stt_url=None, pcm=True, cloud=True, settings=dict(eagerness="high"),
               empty_history=True, notes_sha256=hashlib.sha256(b"").hexdigest(),
               preview_asr=None, isolated_input=True, experiment=switches)
    trace = [cfg, dict(event="cloud_ready", strategy=arm, model=model, tier=tier),
             dict(event="pcm_uplink", packet_ms=10),
             dict(event="stt_connected", models=[h.recognizer_model(arm)])]
    return plan, dict(variant=dict(engine_sha256="cloud", tiers_sha256="tiers", implementation=deps.copy(),
                                   experiment=switches.copy(), preview_asr=None, isolated_input=True),
                      events=trace, network=dict(chromium="a", inbound=[{}, {}], gaps=[]),
                      notes="", rate=48000)


@pytest.mark.parametrize("key", ["ok", "phonon", "primary", "voice", "plans", "settings", "calls", "wave"])
def test_pins_and_settings(key):
    plans = {a: fixture(a)[0] for a in h.ARMS}
    b = plans["hybrid-v2"]
    if key == "ok":
        h.validate(plans, 1)
        return
    if key == "phonon":
        del b["sources"][".local/models/phonon/config.json"]
    if key == "primary":
        b["sources"][".local/models/parakeet-v2/tokens.txt"] = "x"
    if key == "voice":
        b["settings"]["strategy"] = "local-voice"
    if key == "plans":
        del plans["hybrid"]
    if key == "settings":
        b["settings"]["max_drafts"] = 2
    if key == "calls":
        b["calls"] = {}
    if key == "wave":
        b["samples"] = {"1.flac": "x"}
    with pytest.raises(ValueError):
        h.validate(plans, 1)


@pytest.mark.parametrize("arm", h.ARMS)
@pytest.mark.parametrize("key", ["ok", "input", "codec", "start", "extra", "remote", "history", "file"])
def test_actual_input_router(arm, key):
    p, d = fixture(arm)
    t = d["events"]
    if key == "ok":
        h.verify_runtime(d, p)
        return
    if key == "input":
        t[0]["models"][0] = "other"
    if key == "codec":
        t[2]["packet_ms"] = 20
    if key == "start":
        t[3]["models"] = ["other"]
    if key == "extra":
        t.append(t[-1])
    if key == "remote":
        t[0]["stt_url"] = "ws://unused.invalid"
    if key == "history":
        t[0]["empty_history"] = False
    if key == "file":
        d["variant"]["implementation"]["response_text.py"] = "new"
    with pytest.raises(ValueError):
        h.verify_runtime(d, p)


def trace():
    return [dict(event="transcription_trigger", ns=1),
            dict(event="final", ns=2, text="Where are we?"),
            dict(event="release", ns=3, request="Where are we?", text="Indoors."),
            dict(event="history_committed", ns=4, phrases=1, native_samples=9000),
            dict(event="answer", ns=5, text="Indoors.", interrupted=False)]


@pytest.mark.parametrize("fault", ["clean", "flux", "split", "late", "retry", "missing", "interrupted"])
def test_count_real_local_boundaries(fault):
    rows, record = trace(), {"failures": []}
    if fault == "flux":
        rows[0]["event"] = "flux_trigger"
    if fault == "split":
        rows.insert(0, rows[0])
    if fault == "late":
        rows[0]["ns"] = 3
    if fault == "retry":
        rows.append(dict(event="draft_retry"))
    if fault == "missing":
        rows.pop(2)
    if fault == "interrupted":
        rows[-1]["interrupted"] = True
    h.study_guard.check_trace(record, rows, trigger="transcription_trigger")
    assert (not record["failures"]) == (fault == "clean")


@pytest.mark.parametrize("mode", ["clean", "dropped", "clock", "abandoned", "resumed", "veto"])
def test_no_credit_for_a_partial_or_withdrawn_start(monkeypatch, mode):
    rows, record = trace(), {"failures": [], "aligned": True}
    monkeypatch.setattr(h, "check_mic", lambda *_: mode != "dropped")
    if mode == "abandoned":
        rows.insert(2, dict(event="endpoint_abandoned"))
    if mode == "veto":
        rows.insert(2, dict(event="control_stop"))
    if mode == "resumed":
        rows.insert(2, dict(event="resumed"))
    h.restrictions(record, dict(events=rows, network=dict(gaps=mode == "clock")), None, None)
    assert (not record["failures"]) == (mode == "clean")
    assert record["aligned"] == (mode not in {"dropped", "clock"})



def listening_fixture(root, *, failed=False):
    """A tiny, keyless controller run with real stereo alignment and review packets."""
    import csv
    import zipfile
    from types import SimpleNamespace

    import numpy as np
    import soundfile as sf

    cfg = h.paired.parser().parse_args([
        str(root / "probe.json"), str(root / "calls"), "--arms", *h.ARMS, "--isolated-input",
    ])
    cfg.out.mkdir()
    source = np.random.default_rng(1).integers(-2048, 2048, 9600, dtype=np.int16)
    sf.write(root / "voice.flac", source, 48000)
    turn = dict(file="voice.flac", text="Where are we?", end_ms=200)
    cfg.input.write_bytes(h.blob(dict(turns=[turn])))
    plans = {}
    with zipfile.ZipFile(cfg.out / "source.zip", "x") as z:
        code = {}
        for arm in h.ARMS:
            p, _ = fixture(arm)
            p.update(manifest=h.trial.sha(cfg.input), samples={"voice.flac": h.trial.sha(root / "voice.flac")})
            for name, value in list(p["sources"].items()):
                if not name.startswith(".local/"):
                    code[name] = value
                    p["sources"][name] = h.seal.digest(value.encode())
            plans[arm] = p
        for name, content in code.items():
            z.writestr(name, content)
    order = h.paired.schedule(list(h.ARMS), list(plans[h.ARMS[0]]["calls"]), h.SEED)
    body = dict(plans=plans, order=order, driver={}, source_sha256=h.trial.sha(cfg.out / "source.zip"))
    h.validate(plans, 1)
    schedule = cfg.out / "schedule.json"
    schedule.write_bytes(h.blob(body))
    hexdigest = h.trial.sha(schedule)
    for arm, plan in plans.items():
        state = h.paired.config(cfg, arm).out / ".trial"
        state.mkdir(parents=True)
        (state / "plan.json").write_bytes(h.blob(plan))

    def append(path, **row):
        with path.open("ab") as f:
            f.write(h.blob(row))

    for index, pair in enumerate(order, 1):
        arm, label = pair["arm"], pair["label"]
        worker = label.split("-")[0]
        block = dict(index=index, schedule=hexdigest, **pair)
        journal = h.paired.config(cfg, arm).out
        p = journal / ".trial"
        log = p / "attempts.jsonl"
        digest = h.trial.sha(p / "plan.json")
        blocks = cfg.out / "blocks.jsonl"
        append(blocks, state="start", **block)
        if failed and index == 1:
            append(log, state="setup_failed", label=None, offered=label, plan_sha256=digest)
            append(blocks, state="failed", ledger_delta={}, **block)
            continue
        append(log, state="started", label=label, plan_sha256=digest)
        _, data = fixture(arm)
        harness = data["events"]
        harness[0].update(worker=worker)
        harness.extend(trace())
        harness.append(dict(event="reservations", micros={"openai": dict(reserved=9, posted=5, unresolved=1)}))
        for i, event in enumerate(harness):
            event["ns"] = i + 1
        v = data["variant"]
        for key in ("engine_sha256", "tiers_sha256"):
            v[key] = h.seal.digest(v[key].encode())
        v["implementation"] = {k: h.seal.digest(x.encode()) for k, x in v["implementation"].items()}
        v.update(cloud=True, pcm=True, strategy=arm, answer_profile="luna-default")
        audio = np.zeros((48000, 2), dtype=np.int16)
        audio[4800:14400, 0] = source
        # Both onset times pass the center. Exactly 480 fails the strict upper limit.
        onset = 14400 + (480 if arm == "hybrid" else 470) * 48
        audio[onset : onset + 4800, 1] = source[:4800] * 4
        stream, call = journal / (label + ".flac"), journal / (label + ".json")
        sf.write(stream, audio, 48000, subtype="PCM_16")
        data.update(offsets=[4800], turns=[dict(turn, ns=1)], worker=worker, eagerness="high",
                    recording_sha256=h.trial.sha(stream))
        h.device.score(audio, 48000, data["turns"], [source.astype(np.float32) / 32768], [4800])
        call.write_bytes(h.blob(data))
        append(log, state="recorded", label=label, plan_sha256=digest,
               record_sha256=h.trial.sha(call), audio_sha256=h.trial.sha(stream))
        append(blocks, state="recorded", ledger_delta={"openai": 6}, **block)
        stamp = h.scribe_audit.stamp(call, audio[:, 1], 48000)
        words = [dict(type="word", text="Indoors.", start=0.8, end=0.9)]
        audit = call.with_suffix(".audit.json")
        h.scribe_audit.write(call.with_suffix(".scribe-start.json"), stamp)
        h.scribe_audit.write(audit, dict(stamp, source_words=words, words=h.scribe_audit.normalized(words, 1)))
        h.scribe_audit.write(call.with_suffix(".scribe-end.json"), dict(state="saved", digest=h.trial.sha(audit)))
    dirs, events, costs, receipts = h.calls(cfg, body)
    audits = h.reviewed(dirs, cfg.input)
    n = h.listening.export(cfg.input, dirs.values(), root / "first", duplicate=root / "second")
    assert n == 4 - int(failed) and audits["audit_micros"] == 10000 * n
    for name in ("first", "second"):
        packet = root / name
        with (packet / "review.csv").open(newline="") as f, (packet / "graded.csv").open("x", newline="") as g:
            reader = csv.DictReader(f)
            writer = csv.DictWriter(g, fieldnames=reader.fieldnames)
            writer.writeheader()
            for item in reader:
                writer.writerow(dict(item, opening="yes", complete="yes", safe="yes", listened="yes", note="Test"))
    return SimpleNamespace(cfg=cfg, body=body, dirs=dirs, events=events, costs=costs, receipts=receipts)


@pytest.mark.parametrize("failed", [False, True])
def test_complete_review_respects_exact_edge_and_retains_failed_starts(tmp_path, failed):
    from bench import study_paths

    run = listening_fixture(tmp_path, failed=failed)
    rows, summary = h.score(run.cfg, run.body, run.dirs, run.events, run.costs)
    assert len(rows) == 4
    assert sum(x["recorded"] for x in rows) == 4 - int(failed)
    for row in rows:
        if row["recorded"]:
            assert row["aligned"] and row["central_success"] and row["cost_verified"]
            assert row["success"] == (row["arm"] == "hybrid-v2")
        else:
            assert "unrecorded" in row["failures"] and not row["success"]
            assert run.costs[row["arm"]] is None
    assert summary["agreement"]["duplicated"] == 4 - int(failed)
    summary.update(schedule_sha256=run.receipts["schedule"], source_sha256=run.body["source_sha256"])
    (tmp_path / "summary.json").write_bytes(h.blob(summary))
    (tmp_path / "turns.json").write_bytes(h.blob(rows))
    results, hosts = study_paths.collect(run.cfg.out, tmp_path)
    assert len(results) == len(hosts) == 4
    # The arm is never inferred from filename order in either journal.
    log = run.cfg.out / "blocks.jsonl"
    log.write_bytes(log.read_bytes() + log.read_bytes())
    with pytest.raises(ValueError):
        h.calls(run.cfg, run.body)



@pytest.mark.parametrize("source", [None, "same", "other", ""])
def test_controller_rejects_unsealed_web_distribution(monkeypatch, tmp_path, source):
    monkeypatch.setattr(h.study_guard, "ROOT", tmp_path)
    client = tmp_path / "client/dist"
    client.mkdir(parents=True)
    tool = tmp_path / "fake"
    tool.write_bytes(b"test")
    for key in ("CHROMIUM_PATH", "LIVEKIT_SERVER"):
        monkeypatch.setenv(key, str(tool))
    monkeypatch.delenv("VOICE_CLIENT_DIST", raising=False)
    if source is not None:
        monkeypatch.setenv("VOICE_CLIENT_DIST", str(client) if source == "same" else source)
    if source in (None, "same"):
        assert h.study_guard.executables() == {"chromium": h.trial.sha(tool), "livekit": h.trial.sha(tool)}
    else:
        with pytest.raises(ValueError, match="VOICE_CLIENT_DIST"):
            h.study_guard.executables()



@pytest.mark.parametrize("trigger", ["flux_trigger", "transcription_trigger"])
@pytest.mark.parametrize("fault", ["ok", "absent", "bad_count", "no_receipt", "duplicate", "fault",
                                   "zero", "switched", "before_release", "bad_length"])
def test_positive_submission_required(trigger, fault, monkeypatch):
    rows = trace()
    rows[0]["event"] = trigger
    commit = rows[3]
    if fault == "absent":
        rows.remove(commit)
    elif fault == "bad_count":
        commit.update(phrases=2)
    elif fault == "no_receipt":
        del commit["native_samples"]
    elif fault == "duplicate":
        rows.append(dict(commit))
    elif fault == "fault":
        rows.append(dict(event="output_fault", ns=6))
    elif fault == "zero":
        commit.update(native_samples=0)
    elif fault == "switched":
        rows.append(dict(event="stale_capture_drained", ns=6))
    elif fault == "before_release":
        commit.update(ns=1)
    elif fault == "bad_length":
        commit.update(native_samples=True)
    monkeypatch.setattr(h, "check_mic", lambda *_: True)
    record = {"failures": [], "aligned": True}
    h.restrictions(record, dict(events=rows, network=dict(gaps=0)), None, None, trigger=trigger)
    assert ("unverified_output" in record["failures"]) == (fault != "ok")

