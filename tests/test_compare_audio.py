"""Offline listening exports preserve reviewed evidence and all denominators."""

import base64
import hashlib
import io
import json

import numpy as np
import pytest
import soundfile as sf

from bench.compare_audio import build, pairs, preview


@pytest.fixture
def report(tmp_path):
    # Both recorded turns share a stereo call. The other arm failed at setup.
    folder = tmp_path / "run"
    folder.mkdir()
    path = folder / "worker.flac"
    pcm = np.zeros((16000, 2), dtype=np.int16)
    pcm[1000, 0] = -32768
    pcm[5950, 1] = 16384
    pcm[9000, 0] = 8192
    sf.write(path, pcm, 8000)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    rows = []
    for index in (2, 1):
        row = dict(
            index=index,
            worker="worker",
            unit="same",
            question=f"Question {index}",
            arm="A",
            run="run",
            label="worker",
            uid=f"a{index}",
            rate=8000,
            recorded=True,
            reviewed=True,
            aligned=True,
            correct=True,
            success=False,
            fast=index == 1,
            strict=True,
            central_success=index == 1,
            failures=[],
            recording=sha,
            note="</script><script>alert(0)</script>",
            heard="A",
            proposed="B",
            caller_start=500 if index == 1 else 8000,
            end=2000 if index == 1 else 10000,
            first=5950 if index == 1 else 14000,
            ms=493.75 if index == 1 else 500,
            center=187.5,
            low=175,
            high=200,
        )
        rows.append(row)
        rows.append(
            dict(
                index=index,
                worker="worker",
                unit="same",
                question=row["question"],
                arm="B",
                run="failed",
                label="worker",
                uid=f"b{index}",
                recorded=False,
                reviewed=False,
                correct=False,
                success=False,
                failures=["failed_attempt", "unrecorded"],
                note="",
                strict=True,
            )
        )
    summary = {
        "arms": {
            "A": {"all": dict(offered=2, correct=2, correct_in_time=0, unrecorded=0)},
            "B": {"all": dict(offered=2, correct=0, correct_in_time=0, unrecorded=2)},
        }
    }
    return summary, rows, tmp_path


def test_export_keeps_samples_and_report_decisions(report):
    summary, rows, base = report
    for name, obj in [("summary", summary), ("turns", rows)]:
        (base / (name + ".json")).write_text(json.dumps(obj))
    out = base / "listen.html"
    assert build(base, base, out, dataset="heysquad") == 2
    html = out.read_text()
    assert "</script><script>alert(0)" not in html
    packed = html.split('<script id="report" type="application/json">')[1].split("</script>")[0]
    data = json.loads(packed)
    assert "HeySQuAD" in data["source"]["text"]
    (a, b), (second, _) = data["groups"]
    assert a["index"] == b["index"] == 1 and second["index"] == 2
    assert (a["start"], a["stop"], second["start"], second["stop"]) == (0, 8000, 8000, 16000)
    assert a["central_success"] and not a["success"] and not second["success"]
    assert a["note"] == rows[0]["note"] and a["heard"] != a["proposed"]
    assert b["failures"] == ["failed_attempt", "unrecorded"] and "mp3" not in b
    assert a["recording"] == second["recording"] == rows[0]["recording"]
    peaks = base64.b64decode(a["peaks"])
    assert (max(peaks[::2]), max(peaks[1::2])) == (255, 128)
    assert not max(base64.b64decode(second["peaks"])[1::2])
    with pytest.raises(FileExistsError):
        build(base, base, out)


@pytest.mark.parametrize("rate", (8000, 48000))
def test_mono_keeps_silence_timing_and_relative_levels(rate):
    pcm = np.zeros((rate, 2), dtype="int16")
    t = np.arange(rate // 10) / rate
    tone = np.sin(2 * np.pi * 440 * t) * 22000
    pcm[rate // 5 : rate // 5 + len(tone), 0] = tone
    pcm[rate // 2 : rate // 2 + len(tone), 1] = tone / 2
    out = preview(pcm, rate)
    audio, sr = sf.read(io.BytesIO(base64.b64decode(out["mp3"])))
    assert sr == rate and audio.shape == (rate,)
    assert np.corrcoef(audio, pcm.mean(axis=1))[0, 1] > 0.995
    assert np.linalg.norm(audio[: rate // 3]) / np.linalg.norm(audio[rate // 3 :]) == pytest.approx(
        2, abs=0.1
    )


def test_invalid_pairs_or_source_fail_closed(report):
    summary, rows, base = report
    with pytest.raises(ValueError, match="duplicate"):
        pairs(summary, [*rows, rows[0]], base)
    with pytest.raises(ValueError, match="unmatched"):
        pairs(summary, rows[:-1], base)
    with pytest.raises(ValueError, match="unmatched"):
        pairs(summary, [dict(rows[0], unit="other"), *rows[1:]], base)
    with pytest.raises(ValueError, match="Summary"):
        pairs(summary, [dict(rows[0], success=True), *rows[1:]], base)
    with pytest.raises(ValueError, match="Changed recording"):
        pairs(summary, [dict(rows[0], recording="x"), *rows[1:]], base)
    with pytest.raises(ValueError, match="boundaries"):
        pairs(summary, [dict(rows[0], caller_start=100), *rows[1:]], base)
    with pytest.raises(ValueError, match="path"):
        pairs(summary, [dict(rows[0], run="../evil"), *rows[1:]], base)
    path = base / "run" / "worker.flac"
    sf.write(path, np.zeros(16000), 8000)
    for row in rows:
        row["recording"] = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="stereo"):
        pairs(summary, rows, base)
