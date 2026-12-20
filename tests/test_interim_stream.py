"""Offline development comparison tests with synthetic audio and fake sockets."""

import asyncio
import json
import time
from contextlib import asynccontextmanager, closing
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import numpy as np
import pytest
import soundfile as sf

from bench import interim_stream as screen


def nova(text, final=False, pause=False):
    return dict(
        type="Results",
        channel={"alternatives": [{"transcript": text}]},
        is_final=final,
        speech_final=pause,
        start=9999,
    )


def flux(text, event="Update"):
    return dict(type="TurnInfo", event=event, transcript=text, audio_window_end=9999)


def row(arm, *events):
    return dict(events=[screen.event(arm, data, ms) for ms, data in events])


def test_interims_replace_segments_append_and_pause_does_not_finalize():
    trace = row(
        "nova",
        (10, nova("bad guess")),
        (20, nova("Can I", True)),
        (50, nova("buy", False, True)),
        (80, nova("buy tea")),
        (100, nova("buy coffee", True)),
        (120, nova("", True, True)),
        (125, nova("", True, True)),
        (135, nova("today", True, True)),
    )
    assert [full for _, full in screen.hypotheses(trace)] == [
        "bad guess",
        "Can I",
        "Can I buy",
        "Can I buy tea",
        "Can I buy coffee",
        "Can I buy coffee",
        "Can I buy coffee",
        "Can I buy coffee today",
    ]
    stats = screen.score(trace, "Can I buy tea?", "Can I buy coffee today?", 100)
    assert stats["segments"] == 3 and stats["standalone_splits"] == 2
    assert stats["pauses"] == 4 and stats["early_pauses"] == 1
    assert stats["first_reference_ms"] == -20 and stats["first_flux_identity_ms"] == 35
    assert not stats["final_exact"] and stats["edits"] == 2
    assert stats["final_ms"] == 35
    trace = row("nova", (100, nova("I'm ready", False, True)))
    stats = screen.score(trace, "I’m ready!", "I'm ready.", 100)
    assert stats["first_reference_ms"] == 0 and stats["first_flux_identity_ms"] == 0
    assert stats["final_text"] == "" and not stats["final_exact"]


def test_strict_identity_preserves_sign_and_case_and_uses_full_flux_turn():
    pair = {
        "flux": row(
            "flux",
            (10, flux("Keep", "EndOfTurn")),
            (150, flux("-3", "EagerEndOfTurn")),
            (210, flux("-3?", "EndOfTurn")),
        ),
        "nova": row(
            "nova",
            (70, nova("keep 3")),
            (130, nova("Keep -3.")),
            (160, nova("Keep", True)),
            (200, nova("-3", True, True)),
        ),
    }
    summary = screen.summarize([dict(text="Keep -3?", end_ms=100)] * 2, [pair, None])
    stats = summary["arms"]["nova"]
    assert stats["reference"]["before_end"] == 1
    assert stats["flux_identity"]["before_end"] == 0 and stats["flux_identity"]["by_100_ms"] == 1
    assert stats["before_flux_final"] == 1
    assert stats["multiple_final_segments"] == 1 and stats["split_turns"] == 0
    assert stats["errors"] == 1 and stats["edits"] == 2 and stats["final_exact"] == 1
    assert summary["arms"]["flux"]["split_turns"] == 1
    assert summary["turns"][0]["flux"]["first_flux_identity_ms"] == 50
    assert summary["turns"][0]["nova"]["first_flux_identity_ms"] == 30
    assert screen.timing([-1, 0, 100, 101, None])["by_100_ms"] == 3


def test_no_false_target_or_unobserved_final():
    pair = {"flux": row("flux", (50, flux("A"))), "nova": row("nova", (100, nova("A", True)))}
    result = screen.summarize([dict(text="A", end_ms=50)], [pair])
    assert result["arms"]["flux"]["missing_final"] == 1
    assert result["arms"]["nova"]["flux_identity"]["ever"] == 0
    assert result["arms"]["flux"]["reference"]["ever"] == 1


def test_direct_handshake_and_minute_boundaries():
    redirect = screen.InvalidStatus(
        SimpleNamespace(status_code=302, headers={"Location": "wss://invalid"})
    )
    assert screen.Direct.process_redirect(None, redirect) is redirect
    assert screen.reservation(bytes(32000 * 10)) == 20_000
    assert screen.reservation(bytes(32000 * 61)) == 40_000


class Wire:
    def __init__(self, arm):
        self.arm = arm
        self.inbox = asyncio.Queue()
        self.sent = []
        self.closed = False
        if self.arm == "flux":
            self.inbox.put_nowait(dict(type="Connected", request_id="private-id"))

    async def recv(self):
        return json.dumps(await self.inbox.get())

    async def send(self, frame):
        self.sent.append((frame, time.monotonic()))
        if any(frame):
            self.inbox.put_nowait(
                flux("Tea", "EndOfTurn") if self.arm == "flux" else nova("Tea", True, True)
            )


@pytest.fixture
def setup(tmp_path, monkeypatch):
    source = tmp_path / "input.json"
    turns = []
    for i in range(2):
        f = f"hidden-{i}.wav"
        sf.write(tmp_path / f, np.ones(300, dtype=np.int16), 16000)
        turns.append(dict(text="hidden question", end_ms=10, file=f, notes="hidden notes"))
    source.write_text(json.dumps({"turns": turns}))
    monkeypatch.setattr(screen, "LEDGER", tmp_path / "meter" / "test.sqlite")
    monkeypatch.setattr(screen, "os", SimpleNamespace(environ={"DEEPGRAM_API_KEY": "test-key"}))
    wires = []

    @asynccontextmanager
    async def fake(url, **kwargs):
        host = urlsplit(url)
        assert host.netloc == "api.in.deepgram.com" and host.scheme == "wss"
        arm = {"/v2/listen": "flux", "/v1/listen": "nova"}[host.path]
        assert dict(parse_qsl(host.query)) == {k: str(v) for k, v in screen.SETTINGS[arm].items()}
        assert "hidden" not in url and kwargs["proxy"] is None and kwargs["logger"].disabled
        assert kwargs["additional_headers"] == {"Authorization": "Token test-key"}
        with closing(screen.CloudMeter(screen.LEDGER)) as meter:
            assert meter.total() == {"deepgram": 20_000 * (len(wires) + 1)}
        wire = Wire(arm)
        wires.append(wire)
        try:
            yield wire
        finally:
            wire.closed = True

    monkeypatch.setattr(screen, "Direct", fake)
    return source, tmp_path / "results", wires


@pytest.mark.asyncio
async def test_dry_run_is_inert_and_rejects_bad_inputs(setup):
    src, out, wires = setup
    screen.os.environ.clear()
    result = await screen.run(src, out)
    assert result["planned"] == 2 and result["attempted"] == 0
    assert not out.exists() and not screen.LEDGER.parent.exists() and not wires
    with pytest.raises(ValueError, match="prefix"):
        await screen.run(src, out, limit=0)
    with pytest.raises(ValueError, match="DEEPGRAM"):
        await screen.run(src, out, paid=True)
    assert not out.exists() and not wires


@pytest.mark.asyncio
async def test_paced_audio_receipts_timing_resume_and_integrity(setup, capsys):
    src, out, wires = setup
    start = time.monotonic()
    result = await screen.run(src, out, paid=True, limit=1)
    assert result["attempted"] == 1 and len(wires) == 2
    assert json.loads((out / "summary.json").read_text()) == result
    assert [v[0] for v in wires[0].sent] == [v[0] for v in wires[1].sent]
    for w in wires:
        assert w.closed and len(w.sent) == 121
        assert all(isinstance(b, bytes) and len(b) == 640 for b, _ in w.sent)
        assert all(not any(b) for b, _ in w.sent[:20] + w.sent[21:]) and any(w.sent[20][0])
        assert w.sent[20][1] - start >= 0.419
    lines = (out / "records.jsonl").read_text().splitlines()
    for arm, record in json.loads(lines[1])["arms"].items():
        assert len(record["send_slip_ms"]) == 121
        assert record["events"][0]["time_ms"] >= 19
        assert record["max_schedule_slip_ms"] == max(record["send_slip_ms"])
        assert result["turns"][0][arm]["final_ms"] == round(record["events"][0]["time_ms"] - 10, 3)
    await screen.run(src, out, resume=True, limit=1)
    assert len(wires) == 2
    result = await screen.run(src, out, resume=True, paid=True)
    assert len(wires) == 4 and result["attempted"] == 2
    await screen.run(src, out, resume=True, paid=True)
    assert len(wires) == 4
    saved = capsys.readouterr().out + "".join(f.read_text() for f in out.iterdir())
    assert not any(s in saved for s in ("test-key", "private-id", "hidden", "wss://", "Authorization"))
    log = out / "records.jsonl"
    log.write_text(log.read_text().replace("Tea", "Water"))
    with pytest.raises(ValueError, match="digest"):
        await screen.run(src, out, resume=True, paid=True)
    assert len(wires) == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [302, 400, 401, 403, 404, 422])
async def test_stop_on_first_rejection_and_sanitize(setup, monkeypatch, code, capsys):
    src, out, wires = setup

    @asynccontextmanager
    async def reject(*args, **kwargs):
        wires.append(1)
        raise screen.InvalidStatus(SimpleNamespace(status_code=code, headers={"secret": "private-echo"}))
        yield

    monkeypatch.setattr(screen, "Direct", reject)
    with pytest.raises(RuntimeError, match="Stopped"):
        await screen.run(src, out, paid=True)
    assert len(wires) == 1
    record = json.loads((out / "records.jsonl").read_text().splitlines()[-1])
    assert record["arms"]["flux"]["status"] == code
    assert record["arms"]["nova"]["error"] == "PairAborted"
    saved = capsys.readouterr().out + "".join(f.read_text() for f in out.iterdir())
    assert "private-echo" not in saved and "test-key" not in saved


@pytest.mark.asyncio
async def test_interrupted_start_retained_and_changed_audio_refused(setup, monkeypatch):
    src, out, wires = setup

    async def cancelled(*_):
        raise asyncio.CancelledError

    monkeypatch.setattr(screen, "capture", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await screen.run(src, out, paid=True)
    result = await screen.run(src, out, paid=True, resume=True, limit=1)
    assert result["attempted"] == 1 and result["arms"]["nova"]["errors"] == 1
    sf.write(src.parent / "hidden-1.wav", np.zeros(300, dtype=np.int16), 16000)
    with pytest.raises(ValueError, match="Changed"):
        await screen.run(src, out, paid=True, resume=True)
    assert not wires


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        {"type": "Error", "description": "test-key private-echo"},
        nova("test-key"),
        nova("Authorization: private-echo"),
        nova("https://private-echo"),
    ],
)
async def test_stream_error_aborts_both_arms_without_logging_raw_data(setup, monkeypatch, bad):
    src, out, wires = setup

    async def inject(self, frame):
        self.sent.append(frame)
        if self.arm == "nova":
            self.inbox.put_nowait(bad)

    monkeypatch.setattr(Wire, "send", inject)
    with pytest.raises(RuntimeError, match="Stopped"):
        await screen.run(src, out, paid=True)
    assert len(wires) == 2 and all(w.closed and len(w.sent) < 121 for w in wires)
    record = json.loads((out / "records.jsonl").read_text().splitlines()[-1])
    assert record["arms"]["nova"]["error"] == "Rejected"
    assert "test-key" not in str(record) and "private-echo" not in str(record)


@pytest.mark.asyncio
async def test_truncated_log_and_source_drift_fail_closed(setup, monkeypatch):
    src, out, wires = setup

    async def empty(*_):
        return {arm: {"events": []} for arm in screen.SETTINGS}

    monkeypatch.setattr(screen, "capture", empty)
    await screen.run(src, out, paid=True, limit=1)
    with monkeypatch.context() as m:
        m.setattr(screen, "SOURCES", screen.SOURCES[1:])
        with pytest.raises(ValueError, match="Changed"):
            await screen.run(src, out, paid=True, resume=True)
    (out / "records.jsonl").write_text("")
    with pytest.raises(ValueError, match="disagree"):
        await screen.run(src, out, paid=True, resume=True)
    assert not wires
