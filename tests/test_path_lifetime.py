"""Caller latency stays unchanged when worker diagnostics are incomplete."""

from bench.path_analysis import trace


def trial(*events):
    return dict(
        worker="example",
        turns=[dict(ns=n, end_ms=1, aligned=True, ms=702.0) for n in [100, 200, 300]],
        events=[dict(event=key, ns=ns, **fields) for ns, key, fields in events],
    )


def test_preview_availability_includes_startup_and_excludes_shutdown():
    unavailable = trial((1, "preview_unavailable", {}))
    assert all(trace(unavailable, n)["preview_off"] for n in range(3))
    ended = trial(
        (1, "preview_connected", {}),
        (350, "input_stats", {}),
        (351, "preview_disconnected", {}),
    )
    assert not any(trace(ended, n)["preview_off"] for n in range(3))


def test_preview_disconnect_persists_into_subsequent_turns():
    call = trial((1, "preview_connected", {}), (240, "preview_disconnected", {}))
    assert [trace(call, i)["preview_off"] for i in range(3)] == [False, True, True]


def test_repeated_phrases_do_not_cause_false_ready_times():
    question, reply = dict(text="Which side?"), dict(text="Left.")
    call = trial(
        (101, "opening", reply),
        (102, "synthesis_input", reply),
        (103, "prepared_pcm", reply),
        (105, "continuation", {}),
        (110, "selection", dict(quiet_ms=300, **question)),
        (111, "permission", question),
        (112, "confirmed", {}),
        (113, "final", question),
        (114, "opening", reply),
        (115, "synthesis_input", reply),
        (116, "release", dict(prepared=False, ready_before_trigger=False, **reply)),
        (117, "prepared_pcm", reply),
    )
    row = trace(call, 0)
    assert row["ms"] == 702.0
    assert not row["prepared"] and not row["ready_at_selection"]
    assert row["submission"] is None and row["opening"] is None and row["voice"] is None
    assert "last_prerequisite" not in row
