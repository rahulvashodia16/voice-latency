from dataclasses import replace

import pytest

from bench.pressure import Request, pressure, requests


def test_reserved_work_cannot_take_recovery_capacity_under_two_writers():
    r = Request(0, 0.5, "openai", True, True)
    traces = [[r] * 6 + [replace(r, start=0.2, optional=False)]]

    def value(reserved):
        return next(x for x in pressure(traces, 2, "recorded", reserved) if x["provider"] == "openai")

    reserved, unguarded = value(True), value(False)
    assert reserved["refused_confirmed"] == 0
    assert reserved["refused_optional"] == 4 and reserved["max_active"] == 10
    assert unguarded["refused_confirmed"] == 2
    assert unguarded["max_active"] == 12


def test_missing_lease_and_bounded_recovery():
    with pytest.raises(ValueError, match="Incomplete"):
        list(requests([dict(event="permit_begin", ns=323, permit=1)]))
    q = Request(0.002, 0.001, "elevenlabs", True, False)
    traces = [[q] * 10 + [replace(q, start=23, optional=False)]]
    r = next(x for x in pressure(traces, 1, "uncertain") if x["provider"] == "elevenlabs")
    assert r["after_cooldown"] == r["refused_confirmed"] == 0
    assert r["refused_optional"] == 7
