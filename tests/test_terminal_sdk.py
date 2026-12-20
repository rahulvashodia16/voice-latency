"""Check terminal primary errors inside each isolated, offline SDK worker."""

import json
import os

import pytest

from tests.test_voice_sdk import probe

pytestmark = pytest.mark.skipif(os.getenv("MEDIA_TEST") != "1", reason="needs both speech SDKs")


@pytest.mark.parametrize("worker", ["livekit", "pipecat"])
def test_terminal_primary_error_during_sdk_output(tmp_path, worker):
    output = probe(tmp_path, worker, "terminal_sdk")
    rows = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
    assert len(rows) == 8
    by = {(row["strategy"], row["phase"]): row for row in rows}
    for strategy in ("adaptive", "assisted"):
        clean, ready, mid, late = (
            by[strategy, phase] for phase in ("clean", "ready", "midphrase", "callback")
        )
        assert clean["callbacks"] == late["callbacks"] == 1
        assert clean["history"] == 1 and not any(r["history"] for r in (ready, mid, late))
        assert ready["bytes"] == ready["authorized"] == 0
        assert 0 < mid["bytes"] < clean["bytes"] == late["bytes"]
        assert clean["authorized"] == mid["authorized"] == late["authorized"] == 1
