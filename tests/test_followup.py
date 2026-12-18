from collections import Counter, defaultdict

from bench.export import matched_clips
from bench.extension import schedule
from bench.followup import mixed, sip_eagerness, sip_fast
from bench.model_race import requests


def test_sip_semantic_levels_have_matched_prompts_and_order():
    rows = sip_eagerness()
    assert len({r["trial_id"] for r in rows}) == len(rows) == 72
    assert {r["route"] for r in rows} == {"sip"}
    levels = ["low", "medium", "high"]
    pairs = defaultdict(list)
    for r in rows:
        assert r["condition"] == "D" and r["worker"] == "livekit_realtime"
        pairs[(r["pair_id"], r["clip_id"])].append(r["semantic_vad_eagerness"])
    assert len(pairs) == 24 and all(set(p) == set(levels) for p in pairs.values())
    assert set(Counter(k[1] for k in pairs).values()) == {2}
    for column in zip(*pairs.values(), strict=True):
        assert Counter(column) == {k: 8 for k in levels}


def test_followup_sip_replays_the_same_questions_with_both_workers():
    fast = sip_fast()
    fast_priority = sip_fast("sip_priority")
    assert [(r["worker"], r["clip_id"]) for r in fast_priority] == [
        (r["worker"], r["clip_id"]) for r in fast
    ]
    assert all(r["condition"] == "G5" and r["route"] == "sip" for r in fast_priority)
    assert not {r["trial_id"] for r in fast} & {r["trial_id"] for r in fast_priority}
    assert [(r["clip_id"], r["worker"], r["condition"]) for r in fast] == [
        (r["clip_id"], r["worker"], r["condition"]) for r in schedule("validation")
    ]
    web, phone = mixed("mixed"), mixed("sip_mixed")
    assert len(web) == 48 and len(phone) == 12
    assert {r["condition"] for r in web + phone} == {"H5"}
    assert all(r["route"] == "sip" for r in fast + phone)
    assert {r["clip_id"] for r in phone} <= {r["clip_id"] for r in web}
    assert len({r["category"] for r in phone}) == 6
    for rows in (fast, web, phone):
        assert set(Counter(r["clip_id"] for r in rows).values()) == {2}
        assert len({(r["pair_id"], r["worker"]) for r in rows}) == len(rows)


def test_each_prompt_contributes_one_difference_and_wrong_replies_still_count_for_audio():
    rows = [
        dict(worker="pipecat", phase=p, clip_id=k, valid=v, first_speech_ms=t, first_content_ms=t)
        for p, k, v, t in [
            ("confirm", "a", True, 1000),
            ("confirm", "a", True, 2000),
            ("mixed", "a", True, 1200),
            ("confirm", "b", True, 900),
            ("mixed", "b", False, 1000),
        ]
    ]
    result = matched_clips(rows, "mixed", "confirm")["pipecat"]
    assert result["first_content_ms"] == dict(pairs=1, median_change_ms=-300, faster=1)
    assert result["first_speech_ms"] == dict(pairs=2, median_change_ms=-100, faster=1)


def test_model_race_controls_prompt_history_and_position():
    rows = list(requests())
    assert len(rows) == 72 and rows == list(requests())
    brief = list(requests("compact"))
    paired = list(requests("paired"))
    assert len(paired) == 72 and all(r["clip_id"].startswith("test-") for r, _ in paired)
    for i in range(3):
        counts = Counter((r["prompt"], r["tier"]) for r, _ in paired[i::3])
        assert len(counts) == 3 and set(counts.values()) == {8}
    for i in range(0, 72, 3):
        assert len({r["clip_id"] for r, _ in paired[i : i + 3]}) == 1
    assert {r["clip_id"] for r, _ in brief} == {r["clip_id"] for r, _ in rows}
    assert len(brief) == 12 and all(
        r["prompt"] == "compact" and r["tier"] == "priority" for r, _ in brief
    )
    for i in range(0, 72, 6):
        six = rows[i : i + 6]
        assert len({r["clip_id"] for r, _ in six}) == 1
        expected = six[0][1]["messages"][1:]
        assert all(s["messages"][1:] == expected for _, s in six)
        assert all(s["stream"] and not s["store"] for _, s in six)
    for pos in range(6):
        seen = Counter((x["model"], x["prompt"], x["tier"]) for x, _ in rows[pos::6])
        assert len(seen) == 6 and set(seen.values()) == {2}
