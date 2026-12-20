"""Installed agent outputs must not turn lost samples into permanent history."""

import json
import os

import pytest

from tests.test_voice_sdk import probe

pytestmark = pytest.mark.skipif(os.getenv("MEDIA_TEST") != "1", reason="needs both speech SDKs")


@pytest.mark.parametrize("worker", ["livekit", "pipecat"])
def test_output_receipt_at_the_transport(tmp_path, worker):
    output = probe(tmp_path, worker, "output_sdk")
    rows = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
    by = {row["mode"]: row for row in rows}
    controls = {"clean", "held", "queued"}
    rejected = {"skipped", "changed", "disposed", "cleared"}
    if worker == "pipecat":
        rejected |= {"refused", "disconnected"}
    assert len(rows) == len(by) and set(by) == controls | rejected
    assert {row["callbacks"] for row in rows} == {1}
    assert all(by[key]["complete_samples"] and by[key]["history"] == 1 for key in controls)
    assert all(not by[key]["history"] for key in rejected), rows
