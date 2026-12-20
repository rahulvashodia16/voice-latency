import pytest

from bench.dialogue_pool import compare, measures


def row(script, arm, gap_ms, good):
    return dict(
        script=script,
        arm=arm,
        index=1,
        worker="test",
        manifest=script,
        waveform=script,
        question="Question",
        route="browser",
        uid=f"{script}-{arm}",
        recorded=True,
        reviewed=True,
        aligned=True,
        quality=good,
        correct=good,
        early=gap_ms < 0,
        fast=0 <= gap_ms < 500,
        timed=gap_ms >= 0,
        ms=gap_ms,
        first=gap_ms * 48 + 48000,
        end=48000,
        rate=48000,
        success=good and 0 <= gap_ms < 500,
        robust=False,
        original_success=False,
        louder_success=False,
        opening=good,
        complete=good,
        safe=good,
        starts=1,
        submitted=12,
        released=12,
        diagnostics=dict(
            held=0,
            request="5",
            token_wait="",
            opening="50",
            permission="90",
            voice_wait="15",
            return_residual="3",
        ),
    )


def test_dialogue_pool_preserves_within_script_pairing():
    rows = [
        row("a", "one", 481, True),
        row("b", "one", 504, True),
        row("a", "two", 425, False),
        row("b", "two", 457, True),
    ]
    r = compare(rows, "one", "two")
    assert r["pairs"] == 2 and r["faster"] == 2 and r["paired_median"] == -51.5
    assert r["success_gained"] == r["success_lost"] == r["correct_lost"] == 1
    assert r["both_20_gained"] == 1 and not r["both_20_lost"]
    with pytest.raises(ValueError, match="Incomplete"):
        compare(rows[:-1], "one", "two")
    with pytest.raises(ValueError, match="Duplicate"):
        compare(rows + rows[:1], "one", "two")


def test_dialogue_pool_keeps_premature_responses_and_missing_diagnostics():
    rows = [row("a", "one", -10, False), row("b", "one", 480, True), row("c", "one", 479, True)]
    r = measures(rows)
    assert r["offered"] == 3 and r["early"] == 1 and r["timed"] == 2
    assert r["p50_ms"] == 479.5 and r["p95_ms"] == 480
    assert r["token_wait_n"] == 0 and r["token_wait_p50"] is None
    assert r["both_20"] == 1 and r["submitted"] == 36


def test_partial_recordings_stay_in_pair_and_never_supply_usage_or_credit():
    one = row("d", "one", 310, True)
    two = row("d", "two", 540, False)
    two.update(recorded=False, reviewed=False, aligned=False, ms=None, timed=False)
    for k in ("starts", "submitted", "released", "first", "end"):
        del two[k]
    two["diagnostics"] = dict.fromkeys(two["diagnostics"], "")
    r = measures([two])
    assert r["offered"] == r["unrecorded"] == 1
    assert r["correct_in_time"] == r["timed"] == r["starts"] == 0
    assert r["submitted"] == r["released"] == 0 and r["p50_ms"] is None
    contrast = compare([one, two], "one", "two")
    assert contrast["pairs"] == contrast["correct_lost"] == contrast["success_lost"] == 1
    assert contrast["timed_pairs"] == 0
    with pytest.raises(ValueError, match="Unrecorded"):
        measures([dict(two, correct=True)])
    with pytest.raises(KeyError):
        measures([dict(two, recorded=True)])


@pytest.mark.parametrize("invalid", ["one", "two"])
def test_pair_time_requires_both_recordings_aligned(invalid):
    one = row("a", "one", 330, True)
    two = row("a", "two", 540, True)
    damaged = one if invalid == "one" else two
    # The sample positions survive a local callback gap for inspection.
    damaged.update(aligned=False, timed=False, success=False, fast=False)
    check = compare([one, two], "one", "two")
    assert check["pairs"] == 1
    assert check["timed_pairs"] == 0
    assert check["paired_median"] is None
    assert check["faster"] == 0
