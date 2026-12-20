"""No call can receive the reviewer rubric or its field names."""

import json
from unittest.mock import patch

import numpy as np
import pytest

from bench.prospective import RATE, check, render
from bench.trial import sha


def scripts(home, *, short):
    home.mkdir()
    n, size = (1, 6) if short else (2, 10)
    calls = []
    keys = []
    for i in range(1, n + 1):
        rows = [dict(parts=["Describe the signal."]) for _ in range(size)]
        if not short:
            rows[3]["parts"].append("And the range?")
        calls.append(dict(id=i, turns=rows, notes="Sample operating instructions. " * 5))
        keys.append(dict(id=i, turns=["Hidden criterion"] * size))
    hashes = []
    for name, data in [("calls", calls), ("rubric", keys)]:
        p = home / f"{name}.json"
        p.write_text(json.dumps(data))
        hashes.append(f"{sha(p)}  {p.name}")
    (home / "SHA256SUMS").write_text("\n".join(hashes))


@pytest.mark.parametrize("short", [False, True])
def test_separate_keys_preserve_source(tmp_path, short):
    source, out = tmp_path / "src", tmp_path / "out"
    scripts(source, short=short)
    with pytest.raises(ValueError):
        check(source, short=not short)
    x = (0.4 * np.sin(np.arange(RATE) * 2 * np.pi / 20)).astype("float32")
    with patch("bench.prospective.speak", return_value=x) as voice:
        render(source, out, short=short)
    assert voice.call_count == (6 if short else 22)
    evidence = json.loads((out / "provenance.json").read_text())
    assert evidence["voices"] == (["Daniel"] if short else ["Karen", "Rishi"])
    for i, trial in enumerate(evidence["calls"], 1):
        packet = out / str(i) / "input.json"
        review = out / str(i) / "review-only.json"
        assert sha(packet) == trial["manifest"] and sha(review) == trial["references"]
        assert "Hidden criterion" not in packet.read_text()
        assert "Hidden criterion" in review.read_text()
    with pytest.raises(FileExistsError):
        render(source, out, short=short)
    (source / "rubric.json").write_text("[]")
    with pytest.raises(ValueError, match="Changed source"):
        check(source, short=short)
