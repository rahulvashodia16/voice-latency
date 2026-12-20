"""Unrelated notes, no live services. Assert exactly which request can use a paid second profile."""

import json
from unittest.mock import AsyncMock

import pytest

from bench.hearing_gap import RULE
from control import app
from workers.answer import DISPUTE_RULE, disputed_word, instructions


def request(q, a, b):
    return json.dumps(dict(transcript=q, uncertain_word=a, other_hearing=b))


def test_two_anchored_names_without_preference():
    q = "Where can we meet Arden today"
    a = request(q, "arden", "Arlen")
    notes = "Arden works in the lobby. Arlen works in the annex."
    assert DISPUTE_RULE == RULE
    assert disputed_word(notes, q, a) == "Where can we meet [arden | arlen] today"
    reverse = q.replace("Arden", "Arlen")
    assert disputed_word(notes, reverse, request(reverse, "arlen", "Arden")) == disputed_word(
        notes, q, a
    )
    assert instructions(notes, disputed=True) == instructions("") + RULE + "\nCall notes:\n" + notes
    assert disputed_word("", q, a) is None
    assert disputed_word("Arden worked with Carlene.", q, a) is None
    assert disputed_word(notes, "What about Arden now", a) is None
    assert disputed_word(notes, a, a) is None
    for bad in (
        q,
        "{}",
        "null",
        request(q, "arden", "Arlen."),
        request(q, "Arden", "arden"),
        request(q, "arden", "May"),
    ):
        assert disputed_word(notes, q, bad) is None


@pytest.mark.parametrize(
    "q",
    [
        "Ask Arden if Arden knows",
        "Arden and Arlen are colleagues",
        "Ask [Arden]",
        "Ask Arden's supervisor",
    ],
)
def test_no_gap_on_repeated_or_non_isolated_name(q):
    assert disputed_word("Arden or Arlen", q, request(q, "arden", "Arlen")) is None


def test_expensive_route_is_an_explicit_option(monkeypatch):
    s = AsyncMock()
    monkeypatch.setattr(app, "serve", s)
    for args in ([], ["--local"], ["--cloud"], ["--cloud", "--strategy", "hybrid"]):
        with pytest.raises(SystemExit):
            app.main(args + ["--resolve-disputes"])
    s.assert_not_awaited()
    app.main(["--cloud", "--strategy", "assisted"])
    assert s.await_args.kwargs["resolve_disputes"] is False
    app.main(["--cloud", "--strategy", "assisted", "--resolve-disputes"])
    assert s.await_args.kwargs["resolve_disputes"] is True
