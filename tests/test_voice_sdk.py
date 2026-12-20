"""Execute worker-level voice regressions in the pinned adapter environments."""

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(os.getenv("MEDIA_TEST") != "1", reason="needs both speech SDKs")
RUN = """
import runpy,sys
from pathlib import Path

def offline(event,args):
    if event in {"socket.connect","socket.getaddrinfo","socket.sendto"}:
        raise RuntimeError("Network disabled during the adapter test")

sys.addaudithook(offline)
sys.path.insert(0,str(Path.cwd()))
sys.argv=sys.argv[1:]
runpy.run_path(sys.argv[0],run_name="__main__")
"""


def probe(tmp_path, worker, name):
    python = ROOT / "workers" / worker / ".venv/bin/python"
    result = subprocess.run(
        [python, "-I", "-B", "-c", RUN, f"tests/{name}_probe.py", worker],
        cwd=ROOT,
        env=dict(
            HOME=str(tmp_path),
            TMPDIR=str(tmp_path),
            PATH="/usr/bin:/bin",
            OMP_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
            VECLIB_MAXIMUM_THREADS="1",
        ),
        capture_output=True,
        text=True,
        timeout=50,
    )
    assert result.returncode == 0, (result.stdout[-1600:], result.stderr[-1600:])
    return result.stdout


@pytest.mark.parametrize("worker", ["livekit", "pipecat"])
@pytest.mark.parametrize("name", ["stream", "generation", "missed_adapter"])
def test_adapters_without_providers_or_physical_audio(tmp_path, worker, name):
    probe(tmp_path, worker, name)


def test_interleaved_context_deadlines(tmp_path):
    output = probe(tmp_path, "pipecat", "frame")
    data = [json.loads(s) for s in output.splitlines() if s.startswith("{")]
    assert len(data) == 12
    by = {(row["mode"], row["recheck"]): row for row in data}
    for mode in ("early", "late", "edge", "tail", "interrupt", "empty"):
        baseline, current = by[mode, False], by[mode, True]
        assert baseline["timeout"] == current["timeout"]
        if mode in ("early", "late", "edge", "tail"):
            assert current["pcm_appended"] == current["pcm_pushed"] > 0 and current["history"] == 1
            assert current["answer"] and not current["errors"]
        else:
            assert not current["pcm_pushed"] and not current["history"]
            assert bool(current["errors"]) == (mode == "empty")
        if mode in ("edge", "tail"):
            assert baseline["pcm_appended"] > baseline["pcm_pushed"]
            assert current["rechecks"]
