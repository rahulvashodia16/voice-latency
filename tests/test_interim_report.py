from bench.interim_report import difference


def row(a, b, bad=False):
    return {"flux": {"stamp": a, "error": None}, "nova": {"stamp": b, "error": bad}}


def test_before_end_is_strict_and_incomplete_pairs_remain_in_the_union():
    d = difference([row(0, -1), row(-2, None), row(-50, 1), row(150, -400, True)], "stamp")
    assert d["pairs"] == 2 and d["earlier_nova"] == 1 and d["earlier_flux"] == 1
    assert d["median_nova_minus_flux_ms"] == 25
    assert d["deadlines_ms"][0] == dict(flux=2, nova=1, both=0, either=3)
    assert d["deadlines_ms"][-300]["either"] == 0
    assert d["deadlines_ms"][100]["both"] == 2


def test_missing_or_failed_cannot_be_a_hit():
    d = difference([row(None, -1, True), row(None, None)], "stamp")
    assert d["pairs"] == 0
    assert d["median_nova_minus_flux_ms"] is None
    assert all(not r["either"] for r in d["deadlines_ms"].values())
