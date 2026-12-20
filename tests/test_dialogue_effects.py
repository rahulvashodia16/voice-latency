import pytest

from bench.dialogue_effects import landmarks, pairs, shifted


def arm(method="combined"):
    return dict(
        worker="one",
        index=1,
        arm=method,
        route="browser",
        waveform="hash",
        question="Any?",
        manifest="manifest",
        rate=48000,
        end=48000,
        first=71999,
        aligned=True,
        success=True,
        correct=True,
        recorded=True,
    )


def test_timing_is_integer_and_sensitivity_requires_both_marks():
    t = arm()
    assert shifted(t, 0) and shifted(t, 20) and not shifted(t, -20)
    assert not shifted(dict(t, first=72000), 0)
    assert not shifted(dict(t, first=47999), 0)
    assert shifted(dict(t, first=48000), 0)
    assert not shifted(dict(t, aligned=False), 0)
    m = list(pairs([t, arm("joined")], "joined"))
    assert not m[0]["base_both_20"]


def test_missing_and_invalid_pairs_fail():
    t = arm()
    j = arm("joined")
    for rows in ([t], [t, t, j], [t, dict(j, waveform="altered")], [j, dict(t, success=False)], []):
        with pytest.raises(ValueError):
            list(pairs(rows, "joined"))
    absent = dict(j, recorded=False, aligned=False, correct=False, success=False, first=None)
    (hit,) = pairs([absent, t], "joined")
    assert hit["success_delta"] == -1 and hit["correct_delta"] == -1


def test_echoed_phrase_alone_or_a_split_cannot_claim_a_joined_turn():
    join = {"event": "joined_preview", "request": "Is the house empty"}
    choose = {"event": "selection", "text": "Is the house empty?"}
    confirm = {"event": "confirmed"}
    good = landmarks([join, choose, confirm, confirm])
    assert good["matched_selection"] == good["matched_confirmation"] == 1
    for boundary in ("continuation", "speech_start", "endpoint_abandoned", "control_stop"):
        assert not landmarks([join, {"event": boundary}, choose, confirm])["matched_selection"]
        assert not landmarks([join, choose, {"event": boundary}, confirm])["matched_confirmation"]
    assert not landmarks([join, dict(choose, hint=True), confirm])["matched_selection"]
    assert not landmarks([join, dict(choose, text="Is the house full?"), confirm])["matched_selection"]
    assert landmarks([{"event": "permit_end", "certain": False}])["permit_uncertain"] == 1
