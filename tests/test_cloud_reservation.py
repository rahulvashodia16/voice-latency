"""Two local writers cannot both spend the same remaining provider credit."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest

from control.budget import CLOUD_LIMITS, CloudMeter


@pytest.mark.parametrize("provider", CLOUD_LIMITS)
def test_busy_workers_serialize_before_reading_remaining_credit(tmp_path, provider):
    path = tmp_path / "synthetic.db"
    cap = CLOUD_LIMITS[provider] * 10000
    gate = Barrier(2, timeout=5)
    with closing(CloudMeter(path)) as first:
        for p in CLOUD_LIMITS:
            first.reserve(p, CLOUD_LIMITS[p] * 10000 - 200, "initial")

    def attempt(_):
        with closing(CloudMeter(path)) as meter:
            gate.wait()
            try:
                meter.reserve(provider, 100, "conditional")
                return "reserved"
            except RuntimeError as error:
                assert str(error) == f"{provider} spending limit"
                return "blocked"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, range(2))) == ["blocked", "reserved"]
    with closing(CloudMeter(path)) as meter:
        assert meter.total()[provider] == cap - 100
        for p in CLOUD_LIMITS:
            if p != provider:
                assert meter.total()[p] == CLOUD_LIMITS[p] * 10000 - 200
        with pytest.raises(RuntimeError):
            meter.reserve(provider, 100, "at limit")
        meter.reserve(provider, 99, "under")
        with pytest.raises(RuntimeError):
            meter.reserve(provider, 1, "at limit")


def test_settlement_read_by_all_peers(tmp_path):
    path = tmp_path / "synthetic.db"
    cap = CLOUD_LIMITS["openai"] * 10000
    with closing(CloudMeter(path)) as a, closing(CloudMeter(path)) as b:
        a.reserve("openai", cap - 1000, "initial")
        row = a.reserve("openai", 990, "awaiting receipt")
        with pytest.raises(RuntimeError):
            b.reserve("openai", 10, "blocked")
        a.settle_openai(row, 990, 15)
        b.reserve("openai", 984, "reconciled")
        assert a.total() == b.total() == {"openai": cap - 1}
        a.settle_openai(row, 990, 1)
        with pytest.raises(RuntimeError):
            b.reserve("openai", 1, "blocked again")
