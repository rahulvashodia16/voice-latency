"""An authorized complete phrase must reach the receiver without substitutions."""

import hashlib
import json
import os
import subprocess
import wave
from pathlib import Path

import pytest

from bench.marked_speech import CASES, path_for, plan, recordings


def make_files(folder):
    rows = []
    for i, item in enumerate(plan(), 1):
        path = folder / path_for(item)
        # A nonintegral number of twenty-millisecond frames guards the tail.
        with wave.open(str(path), "wb") as wav:
            wav.setparams((1, 2, 24000, 0, "NONE", ""))
            wav.writeframes(bytes([i, 3]) * (2401 + i))
        rows.append(dict(**item, state="begin"))
        rows.append(
            dict(
                **item,
                state="recorded",
                recording=path.name,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            )
        )
    (folder / "offers.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return rows


def test_marked_recording_set(tmp_path):
    rows = make_files(tmp_path)
    pcm = recordings(tmp_path)
    assert sum(map(len, pcm.values())) == len(plan())
    assert len(pcm[CASES[0][0]][0]) == 2 * 2402
    rows[1]["text"] += "!"
    (tmp_path / "offers.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    with pytest.raises(ValueError, match="Different phrase"):
        recordings(tmp_path)


def test_bad_audio(tmp_path):
    make_files(tmp_path)
    (tmp_path / path_for(plan()[0])).write_bytes(b"not audio")
    with pytest.raises(ValueError, match="identity"):
        recordings(tmp_path)


@pytest.mark.skipif(os.environ.get("MEDIA_TEST") != "1", reason="uses the installed LiveKit worker")
def test_cloud_phrase_handoff(tmp_path):
    make_files(tmp_path)
    out = tmp_path / "test.json"
    worker = Path(__file__).resolve().parents[1] / "workers/livekit/.venv/bin/python"
    proc = subprocess.run(
        [worker, "-m", "bench.handoff", out, "--voices", tmp_path],
        capture_output=True,
        text=True,
        timeout=55,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-1000:]
    rows = json.loads(out.read_text())
    assert len(rows) == 4 * len(CASES) + 1
    assert not rows[-1]["released"] and not rows[-1]["samples"] and rows[-1]["case"] == "stale"
    for mode in ["adaptive", "overlap"]:
        exact = [r for r in rows[:-1] if r["mode"] == mode and r["setting"] == "exact"]
        assert len(exact) == len(CASES)
        assert all(r["delivered"] and r["samples"] == r["source_samples"] for r in exact)
