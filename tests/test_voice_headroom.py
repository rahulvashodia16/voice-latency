from bench.voice_headroom import opportunity


def record(gap_ms):
    return dict(
        uid="uid",
        run="call",
        index=1,
        arm="candidate",
        worker="livekit",
        correct=True,
        success=gap_ms < 500,
        ms=gap_ms,
    )


def test_cannot_move_start_before_actual_permission():
    row = record(600)
    times = dict(permission=490, submission=300, voice=550, return_residual=50)
    assert opportunity(row, times)["extra_0"] == 0
    times.update(permission=450)
    assert opportunity(row, times)["extra_0"] == 0
    times.update(permission=449)
    assert opportunity(row, times)["extra_0"] == 1
    assert opportunity(row, times)["extra_minus25"] == 0


def test_no_gain_for_unusable_or_held_answer():
    row = record(513)
    times = dict(permission=200, submission=300, voice=463, return_residual=50)
    assert opportunity(row, times)["extra_minus25"] == 1
    for changes in (dict(held=1), dict(discarded=1), dict(voice=None), dict(return_residual=-2)):
        assert not opportunity(row, times | changes)["extra_0"]
    assert not opportunity(row | dict(correct=False), times)["extra_0"]
    assert not opportunity(record(451), times)["extra_0"]
