from bench.line_recognition import MODES, schedule
from bench.line_report import contrasts, score


def fake(*replies):
    return dict(events=[dict(kind="EndOfTurn", text=x, ms=1750) for x in replies])


def test_reference_never_controls_the_order():
    audio = {uid: dict(wide=b"w", phone=b"p", dither=b"d") for uid in ("a", "b")}
    order = list(schedule(audio, 14))
    assert order == list(schedule(dict(reversed(list(audio.items()))), 14))
    assert len(order) == 8
    for uid in audio:
        offers = [x for x in order if x["uid"] == uid]
        assert {(r["kind"], r["region"]) for r in offers} == set(MODES)
        assert len({r["pcm"] for r in offers}) == 3


def test_number_preservation_does_not_override_split_or_missing_words():
    t = dict(text="Set it to zero five, not zero six.", end_ms=1200)
    good = score(t, fake("Set it to 05, not 06."))
    assert good["exact"] and not good["raw_exact"] and good["endpoint_ms"] == 230
    bad = score(t, fake("Set it to zero five, zero six."))
    assert bad["same_numbers"] and not bad["exact"]
    assert not bad["same_critical_sequence"] and good["same_critical_sequence"]
    for text in (
        "Set it to zero five, north zero six.",
        "Not set it to zero five, zero six.",
        "Send it to zero five, not zero six.",
    ):
        assert not score(t, fake(text))["same_critical_sequence"]
    assert not score(t, fake("Set it to zero five.", "Not zero six."))["exact"]
    assert not score(t, fake())["same_numbers"]
    assert not score(t, fake("Set it to 5, not 6."))["same_numbers"]


def test_one_comparison_per_signal():
    rows = [
        dict(
            file="a",
            kind=k,
            region=r,
            exact=k == "wide",
            same_numbers=k != "dither",
            same_critical_sequence=False,
        )
        for k, r in MODES
    ]
    pairs = list(contrasts(rows))
    expected = {
        (r + " " + k, metric)
        for k, r in MODES
        if (k, r) != ("phone", "in")
        for metric in ("exact", "same_numbers", "same_critical_sequence")
    }
    assert len(pairs) == len(expected)
    assert {(r["alternative"], r["metric"]) for r in pairs} == expected
    assert sum(r["losses"] for r in pairs) == sum(r["wins"] for r in pairs) == 1
