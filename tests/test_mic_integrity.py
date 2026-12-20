"""Static checks on a synthetic virtual microphone. No audible output or API."""

import numpy as np
import pytest

from bench.mic_delivery_audit import compare as audit
from bench.mic_history import describe
from bench.mic_integrity import compare, probes
from bench.mic_speech import quantize


def test_nonzero_edges_and_round_trip():
    for signal in probes():
        assert len(signal) % 480 and (abs(signal) > 1000).all()
        samples = np.pad(signal, (7200, 1200))
        assert compare(samples, signal, 6905)["wrong"] == 0
        samples[7200 + 1600 : 7200 + 2080] = 0
        issue = compare(samples, signal, 6905)
        assert issue["wrong"] == 480 and issue["first"] == [(1600, 2080)]
        assert issue["quiet"] == 480
        assert np.array_equal(quantize(signal.astype("f4") / 32768), signal)


def test_short_capture_rejected():
    with pytest.raises(ValueError):
        compare(np.zeros(3300), probes()[0], 20)


def test_quiet_insertion_is_not_necessarily_voiced_or_a_source_loss():
    signal = probes()[1].copy()
    for active_sides in (2, 1, 0):
        if active_sides < 2:
            signal[1520:2000] //= 128
        if active_sides == 0:
            signal[2000:2480] //= 128
        captured = np.concatenate([signal[:2000], np.zeros(480, dtype="i2"), signal[2000:]])
        r = describe(signal, audit(signal, captured, 480))
        assert r["gap480"] and r["quiet_adjacent"] and not r["exact"]
        assert r["quiet_near"] == (active_sides > 0)
        assert r["quiet_between"] == (active_sides == 2)


def test_interior_content_not_reported_as_silence():
    signal = probes()[1]
    added = np.full(480, 1234, dtype="i2")
    captured = np.concatenate([signal[:2000], added, signal[2000:]])
    result = describe(signal, audit(signal, captured, 480))
    assert result["gap480"] and not result["quiet480"] and not result["quiet_adjacent"]


def test_absent_data_cannot_be_exact():
    result = describe(probes()[0], dict(diagnostic="missing_recording"))
    assert not result["exact"] and result["unmatched_peak"] is None
