import json
from collections import Counter

import numpy as np
import pytest
import soundfile as sf

from bench import paired, trial


def test_balanced_order_keeps_caller_within_every_block():
    labels = [f"{w}-{i:02}" for w in ("a", "b") for i in range(24)]
    arms = ("early", "private", "text", "combined")
    order = paired.schedule(arms, labels, 123)
    assert order == paired.schedule(arms, labels, 123)
    assert order != paired.schedule(arms, labels, 140)
    assert Counter(x["label"] for x in order) == {k: 4 for k in labels}
    for start in range(0, len(order), 4):
        block = order[start : start + 4]
        assert len(set(x["label"] for x in block)) == 1
        assert set(x["arm"] for x in block) == set(arms)
    positions = Counter((x["label"][0], i % 4, x["arm"]) for i, x in enumerate(order))
    assert set(positions.values()) == {6}
    with pytest.raises(ValueError):
        paired.schedule(["combined", "combined"], labels, 1)


def synthetic(tmp_path, monkeypatch, *flags):
    monkeypatch.setattr(trial, "code_paths", lambda _: [])
    monkeypatch.setattr(paired, "totals", lambda: {})
    m = tmp_path / "input.json"
    sf.write(tmp_path / "q.wav", np.zeros(16000), 16000)
    m.write_text(json.dumps(dict(turns=[dict(file="q.wav", text="Example?", end_ms=820)])))
    return paired.parser().parse_args(
        [
            str(m),
            str(tmp_path / "block"),
            "--arms",
            "text",
            "combined",
            "--worker",
            "livekit",
            "--paid",
            *flags,
        ]
    )


def test_arms_cross_timing_and_synthesis(tmp_path, monkeypatch):
    args = synthetic(tmp_path, monkeypatch)
    flags = {arm: paired.config(args, arm) for arm in paired.ARMS}
    assert {a for a, c in flags.items() if c.native_end} == {"confirmed", "text", "private"}
    assert {a for a, c in flags.items() if c.text_only} == {"text", "confirmed", "early"}
    assert {a for a, c in flags.items() if c.confirmed_only} == {"confirmed"}
    assert flags["overlap"].strategy == "overlap"
    local = {"phonon", "local-values"}
    assert {a for a, c in flags.items() if c.strategy == "local-voice"} == local
    assert {a for a, c in flags.items() if c.direct_values} == {"values", "local-values"}
    assert {a for a, c in flags.items() if c.complete_voice} == {"buffered"}
    assert {a for a, c in flags.items() if c.clarify_missed} == {"ask", "verified"}
    assert {a for a, c in flags.items() if c.verify_missed} == {"verified"}
    hybrids = {"hybrid", "hybrid-v2"}
    assert {a for a, c in flags.items() if c.strategy == "assisted"} == set(flags) - local - {"overlap"} - hybrids
    assert {a for a, c in flags.items() if c.strategy in hybrids} == hybrids
    settings = {
        (c.native_end, c.text_only, c.confirmed_only) for name, c in flags.items() if name != "overlap"
    }
    assert len(settings) == 5
    assert (False, True, False) in settings


@pytest.mark.asyncio
async def test_seal_first_and_do_not_rebill_after_setup_failure(tmp_path, monkeypatch):
    args = synthetic(tmp_path, monkeypatch)
    offered = []

    async def test_call(c, rate, route, journal):
        assert (args.out / "schedule.json").exists()
        assert all(
            (args.out / ("block-" + name) / ".trial" / "plan.json").is_file() for name in args.arms
        )
        assert rate == 48000 and c.worker == ["livekit"] and c.only == 1 and not c.resume
        offered.append(c.out.name)
        if len(offered) == 1:
            raise OSError("test failure")
        journal.begin("livekit-01")
        out = c.out / "livekit-01.json"
        out.write_text("{}")
        out.with_suffix(".flac").write_bytes(b"test")
        journal.saved(out)

    monkeypatch.setattr(paired.device, "_run", test_call)
    await paired.run(args)
    assert set(offered) == {"block-text", "block-combined"}
    args.resume = True
    await paired.run(args)
    assert len(offered) == 2
    args.seed += 1
    with pytest.raises(ValueError, match="Mismatched trial"):
        await paired.run(args)
    assert len(offered) == 2


def test_phonon_compares_only_delivery(tmp_path, monkeypatch):
    args = synthetic(tmp_path, monkeypatch, "--preview-asr", "v2-retry")
    args.arms = ["combined", "phonon"]
    _, configs, body = paired.prepare(args)
    assert {k: v.strategy for k, v in configs.items()} == {"combined": "assisted", "phonon": "local-voice"}
    assert all(v.preview_asr == "v2-retry" for v in configs.values())
    control = body["plans"]["combined"]["settings"]
    local = body["plans"]["phonon"]["settings"]
    assert {**control, "strategy": "local-voice"} == local
    assert not local.get("recover_speech")
    for variant in ("adaptive", "local-voice"):
        args.strategy = variant
        args.preview_asr = None
        with pytest.raises(ValueError, match="Phonon"):
            paired.prepare(args)


def test_local_input_comparison_does_not_mix_a_private_preview_with_the_primary(tmp_path, monkeypatch):
    monkeypatch.setattr(paired.study_guard, "executables", lambda: {"chromium": "test", "livekit": "test"})
    args = synthetic(tmp_path, monkeypatch, "--preview-asr", "v2-retry", "--isolated-input")
    args.arms = ["hybrid", "hybrid-v2", "combined", "phonon"]
    _, configs, body = paired.prepare(args)
    before = body["plans"]["hybrid"]["settings"]
    after = body["plans"]["hybrid-v2"]["settings"]
    assert {**before, "strategy": "hybrid-v2"} == after
    assert before["strategy"] == "hybrid" and before["preview_asr"] is None
    assert before["isolated_input"] and after["isolated_input"]
    for arm in ("combined", "phonon"):
        assert configs[arm].preview_asr == "v2-retry"
    args.arms = ["hybrid", "hybrid-v2"]
    with pytest.raises(ValueError, match="preview"):
        paired.prepare(args)
    args.preview_asr = None
    _, configs, body = paired.prepare(args)
    assert len(body["order"]) == 2
    assert all(c.preview_asr is None for c in configs.values())

