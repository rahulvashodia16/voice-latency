"""Protect demo scoring, isolation and the public review links."""

import re
from pathlib import Path
from urllib.parse import unquote

import pytest

from bench.interview_review import grade, summary

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    "ms,aligned,useful,result",
    [
        (-1, True, True, "Early"),
        (0, True, True, "In time"),
        (499.99, True, True, "In time"),
        (500, True, True, "Late"),
        (110, True, False, "Content miss"),
        (80, False, True, "Uncertain"),
        (None, True, False, "Missing"),
    ],
)
def test_timing_and_content_are_both_required(ms, aligned, useful, result):
    assert grade(dict(ms=ms, aligned=aligned), useful) == result


def test_unreliable_or_missing_replies_cannot_shrink_denominator():
    fast = dict(verdict="In time", ms=380, aligned=True)
    late = dict(verdict="Late", ms=615, aligned=True)
    early = dict(verdict="Early", ms=-42, aligned=True)
    failure = dict(verdict="Missing", ms=None, aligned=False)
    assert summary([fast] * 9 + [late])["passed"]
    assert not summary([fast] * 9 + [early])["passed"]
    r = summary([fast] * 8 + [late, failure])
    assert r["timely"] == 8 and r["n"] == 10 and r["p95"] == 615 and not r["passed"]


@pytest.mark.parametrize("page", ["README.md", "REPORT.md", "results/interview/README.md"])
def test_review_links_resolve(page):
    p = ROOT / page
    for target in re.findall(r"\]\(([^)]+)\)", p.read_text()):
        if "://" in target or target.startswith("#"):
            continue
        path = p.parent / unquote(target.split("#")[0])
        assert path.exists() and path.stat().st_size > 0, path
