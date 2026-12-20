"""Re-score the released clips from the caller's audio clock with no inference server."""

import csv
import json
from collections import Counter, defaultdict

import pytest
import soundfile as sf

from bench.device import read_inputs, score
from bench.device_results import (
    CALLERS,
    DEST,
    PUBLIC_AUDIO,
    PUBLIC_RUNS,
    ROUTES,
    WORKERS,
    replays,
    selected_turns,
    sha,
    summarize,
    timing,
)
from control.rooms import ROOT


def test_every_local_attempt_present_and_reproducible():
    calls = json.loads((DEST / "measurements.json").read_text())
    assert len({c["recording"] for c in calls}) == len(calls)
    by = defaultdict(list)
    inputs = {}
    for c in calls:
        audio = DEST / c["recording"]
        assert audio.resolve().is_relative_to(DEST)
        assert sha(audio) == c["sha256"]
        pcm, sr = sf.read(audio, dtype="int16")
        assert len(pcm) == c["samples"] and sr == c["rate"]
        meta = c["network"]
        group = c["turns"][0]["group"]
        if group.startswith("transfer-"):
            assert c["variant"]["concise"] == (group not in {"transfer-base", "transfer-adapter"})
            assert bool(c["variant"]["adapter"]) == (group in {"transfer-adapter", "transfer-context"})
        assert (c["model"] == "Qwen3.5 4B") == group.endswith("-large")
        if sr == 8000:
            assert meta.get("short_buffer",False) == (group=="phone-shorter")
            assert all(t["browser_interval_excess_ms"] is None for t in c["turns"])
            assert meta["codec"] == "PCMU" and meta["auth"] and meta["bye_ok"]
            assert meta["missing_sequences"] == 0
            for turn in c["turns"]:
                assert turn["sip_anchor_spread_ms"] >= 0
                assert (turn["sip_final_estimate_ms"] is None) == (turn["segments"] != 1)
        else:
            assert all(turn["sip_final_estimate_ms"] is None for turn in c["turns"])
            assert sr == 48000 and isinstance(meta["gaps"], list)
            for pos, count in meta["gaps"]:
                for t in c["turns"]:
                    if t["aligned"] and t["first"] is not None:
                        assert pos > t["first"] or pos + abs(count) <= t["start"]
        manifest = CALLERS / c["source"] / "input.json"
        assert sha(manifest) == c["source_sha256"]
        if (manifest, sr) not in inputs:
            inputs[manifest, sr] = read_inputs(manifest, sr)
        scenario, clips = inputs[manifest, sr]
        turns = c["turns"]
        indices = [t["turn"] - 1 for t in turns]
        refs = [scenario["turns"][i].copy() for i in indices]
        score(pcm, sr, refs, [clips[i] for i in indices], c["offsets"], meta.get("gaps", []))
        for t, ref in zip(turns, refs, strict=True):
            assert t["question"] == ref["text"]
            for key in ("start", "end", "first", "aligned"):
                assert ref[key] == t[key]
            assert t["gap_ms"] == ref["ms"]
            assert timing(ref["ms"], ref["aligned"]) == t["timing"]
            by[t["group"], t["worker"]].append(t)
    with (DEST / "summary.csv").open() as f:
        summaries = {(r.pop("group"), r.pop("worker")): r for r in csv.DictReader(f)}
    assert by.keys() == summaries.keys() == {(g, w) for g in ROUTES for w in WORKERS}
    for (g, w), rows in by.items():
        manifest = CALLERS / ROUTES[g] / "input.json"
        count = len(json.loads(manifest.read_text())["turns"])
        assert [r["turn"] for r in rows] == [i + 1 for i in selected_turns(g, count)]
        assert {
            key: str(value) if value is not None else "" for key, value in summarize(rows).items()
        } == summaries[g, w]
    deck = json.loads((DEST / "calls.json").read_text())
    assert list(replays(calls)) == [c for c in deck if not c["id"].startswith("on-device/guests/")]


def test_dynamic_local_caller_saw_only_recorded_sip_audio(tmp_path):
    from bench.device_results import guest_calls

    deck = json.loads((DEST / "calls.json").read_text())
    calls = list(guest_calls(DEST, tmp_path))
    assert len(calls) == 2
    assert calls == [c for c in deck if c["id"].startswith("on-device/guests/")]
    for worker in WORKERS:
        record = json.loads((DEST / f"guests/{worker}.json").read_text())
        assert record["caller_adapter"] is None
        assert not record["turns"][0]["caller_usage"]["heard"]
        assert all(t["caller_usage"]["heard"] for t in record["turns"][1:])


def test_browser_clock_discrepancy_uses_recording_samples_and_host_elapsed_time():
    from bench.device_results import browser_intervals

    call = dict(rate=48000, turns=[dict(ns=1_000_000_000,start=480),dict(ns=2_600_000_000,start=48480)],
                events=[dict(event="input_stats",ns=3_710_000_000)])
    assert browser_intervals(call,96480)==[600,110]
    assert browser_intervals({**call,"events":[]},96480)==[600,None]
    assert browser_intervals({**call,"rate":8000},96480)==[None,None]


def test_sip_diagnostic_excludes_extra_delay_on_initial_connection():
    from bench.device_results import phone_estimate

    record = dict(
        rate=8000,
        offsets=[8000, 48000, 80000],
        turns=[dict(ns=9_000_000), dict(ns=6_000_050_000), dict(ns=10_000_090_000)],
    )
    origin, spread = phone_estimate(record)
    assert origin == pytest.approx(100.05)
    assert spread == pytest.approx(0.04)
    assert phone_estimate({**record, "rate": 48000}) is None


@pytest.mark.parametrize("group,prefix", PUBLIC_RUNS.items())
def test_public_audio_reviews_have_separate_timing_and_content(group, prefix):
    from bench.device_results import public_trials, review_public

    view = json.loads((DEST / (prefix + "dashboard.json")).read_text())
    records = json.loads((DEST / "measurements.json").read_text())
    review_public(records, group, DEST / (prefix + "review.csv"))
    assert public_trials(records, group) == view
    assert (
        sha(CALLERS / "public/input.json")
        == "9e2464b892e5035866935f7746c1599077d46e1677c10c2db749c870ae31fb47"
    )
    with (DEST / (prefix + "review.csv")).open() as f:
        reviews = list(csv.DictReader(f))
    with (DEST / "turns.csv").open() as f:
        raw = {t["recording"]: t for t in csv.DictReader(f) if t["group"] == group}
    count=24 if ROUTES[group]=="requests" else 31
    assert len(reviews) == len(raw) == len(view["trials"]) == 2*count
    assert len({t["id"] for t in view["trials"]}) == 2*count
    if group == "replay-context" or ROUTES[group]=="requests":
        digest = sha(ROOT / "bench/adapter/conversations.gguf")
        assert {c["variant"]["adapter"] for c in records if c["turns"][0]["group"] == group} == {digest}
    assert Counter(row["recording"] for row in reviews) == Counter(raw.keys())
    assert Counter(t["source"] for t in view["trials"]) == Counter("on-device/" + p for p in raw)
    assert all(
        row["reason"] and row["rating"] in {"useful", "incorrect", "partial", "unverified"}
        for row in reviews
    )
    for row in view["rows"]:
        subset = [
            (raw[r["recording"]], r["rating"])
            for r in reviews
            if raw[r["recording"]]["worker"] == row["worker"]
        ]
        assert row["attempts"] == len(subset) == count
        assert row["started"] == sum(t["timing"] == "under" for t, _ in subset)
        assert row["margin"] == sum(30 <= float(t["gap_ms"]) < 470 for t, _ in subset if t["timing"]=="under")
        assert row["passed"] == sum(
            rating == "useful" and t["timing"] == "under" and int(t["segments"]) == 1
            for t, rating in subset
        )


def test_adapter_examples_exclude_every_test_question():
    from bench.adapter.data import dialogue_examples

    with (ROOT / "bench/adapter/examples.psv").open() as f:
        rows = list(csv.DictReader(f, delimiter="|"))
    assert Counter(r["split"] for r in rows) == {"train": 64, "valid": 8}
    questions = {r["caller"].strip().lower() for r in rows}
    assert len(questions) == len(rows)
    histories = defaultdict(list)
    for split, name, history in dialogue_examples():
        assert history[0]["role"] == "system"
        assert [m["role"] for m in history[1:]] == ["user", "assistant"] * (
            len(histories[split, name]) + 1
        )
        if histories[split, name]:
            assert history[:-2] == histories[split, name][-1]
        histories[split, name].append(history)
        questions.add(history[-2]["content"].strip().lower())
    assert Counter(split for split, name in histories) == {"train": 17, "valid": 4}
    assert len({name for split, name in histories}) == 21
    assert all(len(x) == 6 for x in histories.values())
    for path in CALLERS.glob("*/input.json"):
        assert all(
            t["text"].strip().lower() not in questions for t in json.loads(path.read_text())["turns"]
        )


def test_paired_changes_include_failures_and_require_matching_questions():
    from bench.device_results import paired_counts

    turns=[
        dict(group=g,worker="livekit",turn=i,question=str(i),timing=state,useful_under_500=i==1 and g=="a")
        for g,states in [("a",("under","under","early","late")),("b",("missing","under","under","uncertain"))]
        for i,state in enumerate(states)
    ]
    starts,useful=paired_counts(turns,"a","b")
    assert starts["attempts"]==4
    assert starts["gained"]==starts["lost"]==starts["both"]==starts["neither"]==1
    assert useful["lost"]==1 and useful["neither"]==3
    with pytest.raises(ValueError):
        list(paired_counts(turns[1:],"a","b"))
    turns[-1]["question"]="changed"
    with pytest.raises(ValueError):
        list(paired_counts(turns,"a","b"))


def test_ratings_are_bound_to_audio_and_timing():
    from bench.device_results import comparison, review_scores

    calls = json.loads((DEST / "measurements.json").read_text())
    expected = json.loads(json.dumps(calls))
    review_scores(calls, DEST / "assessments.csv")
    assert calls == expected
    with (DEST / "comparison.csv").open() as f:
        assert list(csv.DictReader(f)) == [
            {k: str(v) if v is not None else "" for k, v in row.items()} for row in comparison(calls)
        ]
    for c in calls:
        for turn in c["turns"]:
            if "rating" not in turn:
                continue
            if turn["useful_under_500"]:
                assert turn["rating"] == "useful" and not turn["planned_barge_in"]
                assert turn["segments"] == 1 and turn["aligned"] and 0 <= turn["gap_ms"] < 500
            if turn["single_request_ttft_ms"] is not None:
                assert turn["requests"] == 1 and turn["single_request_ttft_ms"] >= 0


def test_adapter_and_pilot_evidence():
    from bench.device_results import decision

    adapter = ROOT / "bench/adapter"
    for filename in ("validation.json", "conversation-validation.json"):
        validation = json.loads((adapter / filename).read_text())
        assert min(validation["scores"], key=validation["scores"].get) == validation["selected"]
    records = json.loads((DEST / "measurements.json").read_text())
    choice = decision(records)
    assert choice == json.loads((DEST / "selection.json").read_text())
    selected = sha(adapter / "conversations.gguf") if choice["selected"] == "context" else None
    assert all(
        c["variant"]["adapter"] == selected
        for c in records
        if c["turns"][0]["group"] == "replay-balanced"
    )
    digests = [
        c["variant"]["adapter"] for c in records if c["variant"]["adapter"] and c["source"] not in PUBLIC_AUDIO
    ]
    assert Counter(digests) == Counter(
        {sha(adapter / "selected.gguf"): 2, sha(adapter / "conversations.gguf"): 8}
    )
    before = json.loads((DEST / "pilot-pipecat/record.json").read_text())
    assert sha(DEST / before["recording"]) == before["sha256"]
    assert len(before["turns"][6]["response"].split(" | ")) == 2
    after = next(c for c in records if c["recording"] == "transfer-adaptive/pipecat.flac")
    assert after["turns"][6]["segments"] == 1 and after["turns"][6]["response"].strip()
    assert " | " not in after["turns"][6]["response"]


@pytest.mark.parametrize(
    "extra,early,selection", [(0, 0, "balanced"), (1, 0, "context"), (1, 1, "balanced")]
)
def test_conservative_model_selection(extra, early, selection):
    from bench.device_results import decision

    calls = []
    for variant, count, cuts in (("balanced", 14, 0), ("context", 14 + extra, early)):
        calls.append(
            {
                "turns": [
                    dict(
                        group="transfer-" + variant,
                        useful_under_500=i < count,
                        timing="early" if i >= 36 - cuts else "under",
                    )
                    for i in range(36)
                ]
            }
        )
    calls.append({"turns": [dict(group="parcel-context", useful_under_500=True, timing="under")] * 20})
    assert decision(calls)["selected"] == selection
    with pytest.raises(ValueError, match="Incomplete"):
        decision(calls[1:])


def test_development_examples_and_language_model_screen():
    from decimal import ROUND_HALF_UP, Decimal
    from statistics import median

    import numpy as np

    from bench.scoring import speech_regions

    path = DEST / "development"
    for c in json.loads((path / "measurements.json").read_text()):
        stereo = path / c["recording"]
        assert sha(stereo) == c["sha256"]
        pcm, rate = sf.read(stereo, dtype="int16")
        assert rate == c["rate"] == 48000
        onsets = {a for a, _ in speech_regions(pcm[:, 1], rate)}
        gaps = []
        for t in c["turns"]:
            assert t["first"] in onsets
            value = round((t["first"] - t["end"]) * 1000 / rate, 3)
            assert np.isclose(value, t["ms"])
            gaps.append(value)
        assert len(gaps) == 8
        # Design.md displays positive half milliseconds rounded up. Pipecat's
        # measured 418.5 would be 418 with Python's ties-to-even round().
        shown = Decimal(str(median(gaps))).to_integral_value(rounding=ROUND_HALF_UP)
        assert shown == {"livekit": 478, "pipecat": 419}[c["worker"]]
        if c["worker"] == "pipecat":
            assert median(gaps) == 418.5

    path = DEST / "model-screen"
    with (path / "turns.csv").open() as f:
        rows = list(csv.DictReader(f))
    prompts = json.loads((path / "prompts.json").read_text())
    assert len(prompts) == 4 and len(rows) == 256
    for i in range(4):
        by = {}
        for model in ["2B", "4B"]:
            sample = [r for r in rows if r["model"] == model and r["prompt"] == str(i)]
            assert len(sample) == 32
            assert all(r["response"] and 0 < int(r["token_ms"]) <= int(r["phrase_ms"]) for r in sample)
            by[model] = [(r["notes"], r["question"]) for r in sample]
        assert by["2B"] == by["4B"]
