from bench.runtime_check import diagnostic


def test_partial_has_no_media_or_event_measurements():
    row = diagnostic({"controller": {"peak_delay_ms": 2.1, "load": [[0, 2, 3, 4], [1, 3, 4, 5]]}})
    assert row["load1_median"] == 2.5
    assert row["controller_peak_ms"] == 2.1
    assert row["loop_peak_ms"] is row["preview_dropped"] is row["gaps"] is None


def test_session_peaks_and_retries_are_separate():
    events = [
        {"event": "input_stats", "media": {"loop_lag": {"peak_ms": 30, "count": 9}}},
        {"event": "draft_retry"},
        {"event": "preview_dropped"},
        {"event": "preview_dropped"},
    ]
    row = diagnostic({"events": events, "network": {"gaps": [], "controller": {"load": []}}})
    assert row["loop_peak_ms"] == 30 and row["load1_median"] is None
    assert row["gaps"] == row["speech_retry"] == 0 and row["draft_retry"] == 1
    assert row["preview_dropped"] == 2 and row["capture_peak_ms"] is None
