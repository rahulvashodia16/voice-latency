import pytest

from bench.tail_exposure import exposure
from bench.text_contrast import hold_range


def event(ns, name, **kwargs):
    return dict(event=name, ns=ns * 1_000_000, **kwargs)


def stream(release=350, terminal=500):
    label = dict(permit=17, provider="elevenlabs")
    phrase = dict(text="A generic phrase.")
    return sorted(
        [
            event(100, "permit_begin", **label),
            event(102, "synthesis_input", **phrase),
            event(103, "provider_sent", **label),
            event(200, "prepared_pcm", **phrase),
            event(release, "release", **phrase),
            event(terminal, "permit_end", **label, certain=True),
        ],
        key=lambda e: e["ns"],
    )


def test_receipt_expiring_during_next_input_remains_with_request():
    assert exposure(stream(350, 655), 0, 600_000_000) == dict(
        state="matched",
        chars=17,
        sent_to_finish_ms=552,
        first_to_finish_ms=455,
        release_to_finish_ms=305,
        unhidden_ms=305,
        past_next_start=True,
    )


@pytest.mark.parametrize("release,finish,risk", [(150, 500, 300), (600, 250, 0), (120, 180, 0)])
def test_shorter_bound_comes_from_later_prerequisite(release, finish, risk):
    data = exposure(stream(release, finish), 0, 700_000_000)
    assert data["unhidden_ms"] == risk


def test_uncertain_joins_are_retained():
    a = stream()
    assert exposure(a[2:], 0, 10**9)["state"] == "nonunique_submission"
    assert exposure(a[:-1], 0, 10**9)["state"] == "unresolved"
    a[-1]["certain"] = False
    assert exposure(a, 0, 10**9)["state"] == "unresolved"
    a[-1]["certain"] = True
    assert exposure(a + [a[0]], 0, 10**9)["state"] == "unresolved"
    a.insert(1, a[1])
    assert exposure(a, 0, 10**9)["state"] == "nonunique_submission"


def test_unchanged_ruling_guard_includes_unsplit_fallback():
    assert hold_range("") == (None, None)
    assert hold_range("Eight minutes.") == (False, False)
    assert hold_range("Only after registration.") == (True, True)
    assert hold_range("Eight minutes. You need proof of purchase.") == (False, True)
    assert hold_range("Dr. Jones must confirm that.") == (True, True)
