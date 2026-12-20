"""Count the verified reply separately from the initial stop and any subsequent sounds."""

import pytest

from bench.interruptions import assess
from control.pool import CloudPool
from control.rooms import Lab


def test_isolated_input_is_explicit_and_bound_to_each_slot(tmp_path, monkeypatch):
    monkeypatch.setattr("control.rooms.LOCAL", tmp_path)
    for flag in (False, True):
        pool = CloudPool(2, strategy="assisted", **({"isolated_input": True} if flag else {}))
        try:
            assert all(slot.isolated_input is flag for slot in pool.slots)
        finally:
            for slot in pool.slots:
                slot.budget.close()
    with pytest.raises(ValueError):
        Lab(local=True, interactive=True, isolated_input="false")
    with pytest.raises(ValueError):
        Lab(isolated_input=True)


def sample():
    trial = dict(
        key="x",
        missing=False,
        digest="a",
        start=1000,
        end=2800,
        rate=1000,
        route="WebRTC",
        strategy="assisted",
        aligned=True,
        lead=200,
        old_start=400,
        regions=[(500, 1300), (1950, 2025), (3070, 4020)],
        heard="answer",
        raw=-850,
    )
    label = dict(kind="replacement", new=2, valid=True, digest="a", note="heard", listened="yes")
    return trial, label


def test_interrupted_remainder_is_not_the_new_onset():
    trial, label = sample()
    result = assess(trial, label)
    assert result["initial_cut_ms"] == 300 and result["old_ends_ms"] == 1025
    assert result["later_bursts_ms"] == [(950, 1025)] and result["overlap_ms"] == 375
    assert result["verified_in_time"] and result["replacement_ms"] == 270
    assert not assess(trial, dict(label, new=1))["verified_replacement"]
    missing = assess(trial, dict(label, new=None, valid=False))
    assert missing["replacement_ms"] is None and missing["old_ends_ms"] == 3020
    with pytest.raises(ValueError):
        assess(trial, dict(label, valid="false"))


def test_acknowledgment_evidence_does_not_count_as_an_answer():
    trial, label = sample()
    label.update(kind="acknowledgment")
    with pytest.raises(ValueError):
        assess(trial, label)
    result = assess(trial, dict(label, new=None))
    assert result["restraint"] and result["verified_in_time"] is None
    assert result["replacement_ms"] is None and result["initial_cut_ms"] is None


def test_command_requires_audible_interruption_and_separates_spoken_receipt():
    item, label = sample()
    label.update(kind="command", new=2)
    stopped = assess(item, label)
    assert stopped["command_stopped"] and not stopped["command_under_500"]
    assert stopped["command_receipt_ms"] == 270 and stopped["old_ends_ms"] == 1025
    assert stopped["verified_in_time"] is None and stopped["restraint"] is None
    assert stopped["verified_replacement"] is None and stopped["replacement_ms"] is None
    for first, valid in [(1, True), (2, False)]:
        assert not assess(item, dict(label, new=first, valid=valid))["command_stopped"]
    label.update(new=None)
    assert not assess(dict(item, regions=[]), label)["command_stopped"]
    assert not assess(dict(item, aligned=False), label)["command_stopped"]
    for end in (1499, 1500):
        row = assess(dict(item, regions=[(720, end)]), label)
        assert row["command_stopped"] and row["command_under_500"] == (end < 1500)
        assert row["command_receipt_ms"] is None


def test_pause_during_listener_sound_requires_connected_audio_on_both_sides():
    item, label = sample()
    label.update(kind="acknowledgment", new=None)

    def gap(**changes):
        return assess(dict(item, **changes), label)["acknowledgment_gap_ms"]

    assert gap() == 1045
    assert gap(regions=[(500, 4050)]) == 0
    assert gap(regions=[(500, 2300)]) is None
    assert gap(aligned=False) is None
    assert gap(regions=[(1140, 2370), (3060, 4820)]) is None
    assert gap(regions=[(500, 1300), (1850, 3800), (4810, 5700)]) == 550
    assert assess(item, dict(label, kind="command"))["acknowledgment_gap_ms"] is None
