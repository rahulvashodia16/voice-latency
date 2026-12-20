import io
import json
import threading

import numpy as np

from workers import recognize


def test_backlogged_decoder_drops_intermediate_jobs_not_input(monkeypatch):
    reading = threading.Event()
    release = threading.Event()
    sampled = []

    def decoder(model, audio):
        reading.set()
        assert release.wait(1)
        sampled.append(len(audio))
        return "Words " + str(len(audio))

    def scripted(raw, model, vad, wait, *, decoder, preview):
        assert preview
        yield "start", ""
        audio = []
        for i in range(18):
            audio.append(np.array([i]))
            decoder(model, audio)
            if i == 0:
                assert reading.wait(1)
        yield "end", ""
        yield "start", ""
        # The main loop must still process mic events with the decoder blocked.
        assert len(lines.getvalue().splitlines()) == 2
        decoder(model, [np.array([1])] * 10)
        release.set()

    lines = io.StringIO()
    monkeypatch.setattr(recognize, "transcribe", decoder)
    monkeypatch.setattr(recognize, "recognize", scripted)
    recognize.private_preview(None, None, None, lines)
    output = list(map(json.loads, lines.getvalue().splitlines()))
    assert output == [["start", ""], ["start", ""], ["partial", "Words 10"]]
    assert sampled == [1, 10]


def test_backlogged_decoder_prints_each_changed_hearing_once(monkeypatch):
    lines = io.StringIO()

    def scripted(raw, model, vad, wait, *, decoder, preview):
        yield "start", ""
        decoder(model, [1])
        yield "end", ""

    monkeypatch.setattr(recognize, "recognize", scripted)
    monkeypatch.setattr(recognize, "transcribe", lambda m, a: "Hear it.")
    recognize.private_preview(None, None, None, lines)
    assert list(map(json.loads, lines.getvalue().splitlines())) == [
        ["start", ""],
        ["partial", "Hear it."],
    ]


def test_private_preview_entry_point_runs_in_worker():
    import subprocess
    from pathlib import Path

    import pytest

    root = Path(__file__).resolve().parents[1]
    exe = root / "workers/pipecat/.venv/bin/python"
    if not exe.exists() or not (root / ".local/models/parakeet/encoder.int8.onnx").exists():
        pytest.skip("Requires optional local speech setup")
    process = subprocess.run(
        [exe, "-m", "workers.recognize", "private-preview"],
        input=bytes(1024 * 10),
        capture_output=True,
        cwd=root,
        env={"PATH": "/usr/bin:/bin"},
        timeout=45,
        check=True,
    )
    assert process.stdout.strip() == b"ready"


async def _preview_failure_scenario():
    from unittest.mock import AsyncMock, MagicMock

    from workers.assisted import Assisted

    preview = Assisted(None, MagicMock(), MagicMock())
    preview._prepare = AsyncMock(side_effect=OSError("startup error"))
    preview._socket = AsyncMock(return_value=AsyncMock())
    preview._read = AsyncMock()
    try:
        await preview.start()
        assert not preview.preview_enabled
        await preview.send(bytes(640))
        preview.primary.send_bytes.assert_awaited_once_with(bytes(640))
        assert preview.preview.empty()
        assert any(call.args[0] == "preview_unavailable" for call in preview.trace.log.call_args_list)
    finally:
        await preview.close()


def test_auxiliary_decoder_failure_still_routes_the_paid_primary():
    import asyncio

    asyncio.run(_preview_failure_scenario())
