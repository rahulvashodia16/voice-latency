"""Private queue regression tests. Only generated PCM, fake VAD and fake decoders."""

import asyncio
import io
import json
import sys
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from bench import preview_refresh as study
from workers import recognize

FRAME = study.FRAME


def block(level=10000):
    return np.full(FRAME, level, dtype="<i2").tobytes()


class Voice:
    def voice_confidence(self, data):
        return float(any(data))


class Model:
    def __init__(self, *answers, gate=False):
        self.answers = iter(answers)
        self.entered = threading.Event()
        self.unblock = threading.Event()
        self.seen = []
        if not gate:
            self.unblock.set()

    def create_stream(self):
        def accept(rate, pcm):
            assert rate == 16000
            self.seen.append(pcm.copy())

        return SimpleNamespace(accept_waveform=accept)

    def decode_stream(self, stream):
        self.entered.set()
        assert self.unblock.wait(3)
        stream.result = SimpleNamespace(text=next(self.answers, "audio"))


class Controlled(io.BytesIO):
    """Hold job one until every later PCM block has reached the scheduler."""

    def __init__(self, data, model, first):
        super().__init__(data)
        self.model = model
        self.first = first

    def read(self, n):
        if self.tell() == self.first * 2 * FRAME:
            assert self.model.entered.wait(3)
        x = super().read(n)
        if not x:
            self.model.unblock.set()
        return x


def simulate(pcm, arm, *answers, first=None):
    model = Model(*answers, gate=first is not None)
    raw = Controlled(pcm, model, first) if first else io.BytesIO(pcm)
    log = io.StringIO()
    report = study.exercise(raw, model, Voice(), log, arm)
    assert report["stream_sha256"] == study.digest(pcm)
    assert report["samples"] == len(pcm) // 2
    assert len(report["frames"]) == len(pcm) // 1024
    assert json.loads(json.dumps(report)) == report
    return report, list(map(json.loads, log.getvalue().splitlines())), model.seen


def test_order_payload_hash_and_probe_drift():
    plan = study.schedule(10)
    assert [r["arm"] for r in plan] == ["original", "refresh", "refresh", "original"]
    assert [r["pair"] for r in plan] == [1, 1, 2, 2]
    assert plan[0]["order"] == plan[1]["order"] == list(range(1, 11))
    assert plan[2]["order"] == plan[3]["order"] == plan[0]["order"][::-1]
    clips = [block(i) * 2 for i in range(1, 11)]
    for spec in plan:
        data, spans = study.payload(clips, spec["order"])
        assert len(data) % (2 * FRAME) == len(data) % (2 * study.PACKET) == 0
        assert spans[-1]["stop"] * 2 == len(data)
        for span in spans:
            i = span["origin"] * 2
            assert not any(data[span["start"] * 2 : i])
            assert data[i : i + 2048] == clips[span["turn"] - 1]
            assert not any(data[i + 2048 : span["stop"] * 2])
    with pytest.raises(ValueError, match="order"):
        study.payload(clips, [1] * 10)
    with pytest.raises(ValueError, match="Changed recognizer"):
        study.instrument(study.RECOGNIZE.read_bytes() + b"\n", vars(recognize), None)


def test_scheduler_identical_to_unmodified_worker_across_soft_end_quiet_and_restart():
    pcm = (
        block(0) * 6
        + block() * 18
        + block(200)
        + block(0)
        + block() * 10
        + block(0) * 9
        + block() * 18
        + block(0) * 9
    )
    raw = io.BytesIO(pcm)
    scheduled = []

    def record(_, audio):
        scheduled.append((raw.tell() // 2, len(audio) * FRAME))
        return ""

    events = [
        [kind, raw.tell() // 2]
        for kind, _ in recognize.recognize(raw, None, Voice(), None, decoder=record, preview=True)
    ]
    baseline = recognize.private_preview
    signatures = []
    for arm in study.ARMS:
        trace, _, _ = simulate(pcm, arm)
        assert trace["segments"] == events
        assert {j["reason"] for j in trace["jobs"]} == {"periodic", "tentative", "quiet", "confirm"}
        assert [
            (j["original"], j["samples"] - (j["sample"] - j["original"])) for j in trace["jobs"]
        ] == scheduled
        assert not any(j["updates"] for j in trace["jobs"] if j["reason"] != "periodic")
        signatures.append(study.signature(trace))
    assert signatures[0] == signatures[1]
    assert recognize.private_preview is baseline


@pytest.mark.parametrize("first_answer", ["draft", ""])
def test_waiting_snapshot_moves_without_new_jobs_or_retimestamping_old_audio(first_answer):
    pcm = b"".join(block(9000 + i) for i in range(23))
    for arm, expected in (("original", 20), ("refresh", 23)):
        raw, events, seen = simulate(pcm, arm, first_answer, "later", first=16)
        first, second = raw["jobs"]
        assert first["status"] == ("published" if first_answer else "superseded_blank")
        assert not first["retry"]
        assert second["eligible_ticks"] == 3
        assert [u["sample"] for u in second["updates"]] == (
            [21 * FRAME, 22 * FRAME, 23 * FRAME] if arm == "refresh" else []
        )
        assert second["original"] == 20 * FRAME and second["sample"] == expected * FRAME
        assert events[-1] == ["partial", "later", expected * FRAME]
        assert len(seen) == 2
        for signal, n in zip(seen, (16, expected), strict=True):
            original = np.frombuffer(pcm[: n * 1024], "<i2").astype(np.float32) / 32768
            np.testing.assert_array_equal(signal, np.pad(original, (0, 2048)))


def test_segment_reset_while_busy_prevents_older_preview():
    pcm = block() * 17 + block(0) * 9 + block() * 18
    trace, events, _ = simulate(pcm, "refresh", "old", "new", first=16)
    assert trace["jobs"][0]["status"] == "old_segment"
    assert any(j["status"] == "reset" for j in trace["jobs"])
    assert [e[0] for e in events].count("start") == 2
    assert [e[1] for e in events if e[0] == "partial"] == ["new"]


@pytest.mark.parametrize("reason", ["periodic", "tentative", "confirm", "quiet", "boundary"])
def test_no_cross_segment_or_gap_mutation(reason):
    probe = study.Probe(io.BytesIO(block() * 18), "refresh")
    for _ in range(16):
        probe.read(1024)
    audio = [object() for _ in range(16)]
    job = probe.offer(None, 1, audio, FRAME * 16, reason)
    probe.read(1024)
    extended = audio + [object()]
    probe.refresh(job, 2, extended, 17 * FRAME)
    probe.refresh(job, 1, extended, 18 * FRAME)
    probe.refresh(job, 1, [object()] + extended[1:], 17 * FRAME)
    probe.refresh(job, 1, audio + [object()] * 4, 20 * FRAME)
    assert not job.row["updates"]
    probe.refresh(job, 1, extended, 17 * FRAME)
    assert len(job.row["updates"]) == int(reason == "periodic")
    _, snapshot, sample = probe.take(job)
    probe.read(1024)
    probe.refresh(job, 1, extended + [object()], 18 * FRAME)
    assert job.row["sample"] == sample and job.audio == snapshot


def test_retry_uses_current_audio_and_a_stale_blank_never_retries():
    pcm = block() * 16
    trace, events, seen = simulate(pcm, "refresh", "", "recovered")
    assert trace["jobs"][0]["retry"]
    assert events[-2:] == [["redecode", True, 16 * FRAME], ["partial", "recovered", 16 * FRAME]]
    assert len(seen) == 2
    np.testing.assert_array_equal(seen[1][:-2048], recognize.dither_copy([seen[0][:-2048]])[0])
    stale, events, seen = simulate(block() + block(0) * 20, "refresh", "", "forbidden", first=2)
    assert stale["jobs"][0]["status"] == "stale_blank"
    assert len(seen) == 1 and [e[0] for e in events] == ["start"]


def test_receipt_stale_thresholds_and_future_sample():
    for event, limit in (("partial", 7200), ("start", 2560)):
        assert not study.receipt([event, "", FRAME], limit + FRAME, 0)["dropped"]
        assert study.receipt([event, "", FRAME], limit + FRAME + 1, 0)["dropped"]
    with pytest.raises(ValueError, match="future sample"):
        study.receipt(["partial", "x", FRAME], FRAME - 1, 0)


def test_paced_pipe_only_sends_audio_and_settings(monkeypatch):
    # Real subprocess and pipes. Child is a stdlib sink, with no model imports.
    sink = """
import sys,json,hashlib
print(json.dumps({"recognize":sys.argv[1]}),flush=True)
data=sys.stdin.buffer.read(1024)
print(json.dumps(["start","",512]),flush=True)
data+=sys.stdin.buffer.read()
frames=[{"sample":s} for s in range(512,len(data)//2+1,512)]
print(json.dumps(dict(samples=len(data)//2,stream_sha256=hashlib.sha256(data).hexdigest(),frames=frames)))
"""
    launch = asyncio.create_subprocess_exec

    async def substitute(*cmd, **opts):
        assert list(cmd) == study.command("refresh", 1)
        assert set(opts["env"]) == {
            "PATH",
            "PYTHONNOUSERSITE",
            "PYTHON_DOTENV_DISABLED",
            *study.THREAD_VARS,
        }
        return await launch(sys.executable, "-B", "-c", sink, study.PIN, **opts)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", substitute)
    pcm = block() * 5
    result = asyncio.run(study.collect(pcm, "refresh", 1, asyncio.subprocess.DEVNULL))
    assert result["events"][0]["kind"] == "start"
    assert result["stream_sha256"] == study.digest(pcm)
    assert len(result["slips_ns"]) == 8


def fixture(arm, events):
    span = dict(start=0, stop=32000, origin=0, turn=1)
    record = dict(
        arm=arm, pair=1, block=1, events=events, slips_ns=[0] * 100, jobs=[], segments=[["start", FRAME]]
    )
    turn = dict(end_ms=1000, text="It's Blue?")
    return record, span, turn


def event(text, frame, arrival_ms, age=0):
    return study.receipt(["partial", text, frame * FRAME], frame * FRAME + age, arrival_ms * 1000000)


def test_arrival_clock_is_separate_from_input_and_obsolete_results_never_count():
    a = event("it’s blue!", 15, 725)
    b = event("It’s Blue.", 20, 910)
    c = event("Other.", 32, 1100)
    raw, span, turn = fixture("original", [a, b, c])
    row = study.score(raw, span, turn)
    assert row["identity_first_ms"] == -90 and row["identity_sample_ms"] == -360
    assert row["words_first_ms"] == -275 and row["words_before200"]
    assert not row["identity_before200"] and row["identity_early"]
    assert row["identity_lost"] and row["final"] == "Other."
    raw["segments"].append(["start", 33 * FRAME])
    row = study.score(raw, span, turn)
    assert row["split"] and row["no_final"] and row["words_lost"]
    missed = study.score(*fixture("refresh", [event("It’s Blue.", 20, 1250, age=8000)]))
    assert missed["drops"] == 1 and missed["identity_first_ms"] is None
    pairs = study.paired([row, missed])
    assert pairs[0]["matched_removed"] and not pairs[0]["later75"]
    assert pairs[0]["gain_ms"] is None and pairs[1]["before200_removed"]
    improved = study.score(*fixture("refresh", [event("It's Blue!", 15, 700)]))
    assert study.paired([row, improved])[0]["gain_ms"] == 210
    assert study.paired([row, improved])[0]["earlier75"]


def test_full_comparison_reconciles_vad_jobs_and_received_text(monkeypatch):
    # Drive the real scheduler with fake VAD/model through both orders.
    # Keep all output in memory and supply receipt times without an audio device.
    from pathlib import Path

    turns = [dict(text="audio", end_ms=500), dict(text="missing", end_ms=550)]
    clips = [block() * 20, block(15000) * 26]
    ready = dict(
        vad="fake",
        vad_weights="fake",
        versions={},
        recognize=study.PIN,
        startup_ns=5000000,
        warm_ns=1000000,
    )
    records = []
    for spec in study.schedule(2):
        pcm, spans = study.payload(clips, spec["order"])
        trace, items, _ = simulate(pcm, spec["arm"])
        events = []
        for item in items:
            sent = ((item[2] + study.PACKET - 1) // study.PACKET) * study.PACKET
            events.append(study.receipt(item, sent, sent * 62500))
        records.append(
            dict(
                **spec,
                **trace,
                ready=ready.copy(),
                events=events,
                spans=spans,
                load=0,
                slips_ns=[0] * (len(pcm) // (2 * study.PACKET)),
            )
        )
    tables = {}
    monkeypatch.setattr(study, "sheet", lambda p, rows: tables.update({p.name: rows}))
    result = study.report(records, turns, Path("."))
    assert all(row["paired_observations"] == 4 and row["recordings"] == 2 for row in result)
    assert len(tables["turns.csv"]) == 8 and len(tables["paired.csv"]) == 8
    assert len(tables["summary.csv"]) == 4 and len(tables["comparison.csv"]) == 2
    assert all(r["words_matched"] <= 1 for r in tables["summary.csv"])
    records[1]["ready"]["vad"] = "changed"
    with pytest.raises(ValueError, match="Runtime changed"):
        study.report(records, turns, Path("."))
    records[1]["ready"]["vad"] = "fake"
    records[1]["frames"][0]["quiet_ms"] = 42
    with pytest.raises(ValueError, match="Changed PCM"):
        study.report(records, turns, Path("."))
    records[1]["jobs"][0]["sample"] += FRAME
    with pytest.raises(ValueError, match="sample stamp|publications"):
        study.validate(records[1])


def test_controlled_refresh_is_reconciled_with_receiver_and_first_hit():
    pcm = block() * 23
    trace, items, _ = simulate(pcm, "refresh", "old", "accurate", first=16)
    events = [study.receipt(item, item[2], item[2] * 62500) for item in items]
    record = dict(**trace, arm="refresh", pair=1, block=2, events=events, slips_ns=[0] * 50)
    study.validate(record)
    span = dict(start=0, origin=0, stop=16000, turn=1)
    row = study.score(record, span, dict(end_ms=900, text="accurate"))
    assert row["refreshed"] == 1 and row["identity_first_refreshed"]
    assert row["identity_first_ms"] == 23 * 32 - 900 and row["total_advance_ms"] == 96
    trace["frames"][20]["dropping"] = True
    with pytest.raises(ValueError, match="VAD guard"):
        study.validate(record)


def test_worker_protocol_warms_before_pcm_without_external_models(monkeypatch):
    """Use test doubles for every model, artifact and optional runtime import."""
    import importlib.metadata

    model = Model("warmup", "heard")
    requests = []

    def load(name, threads):
        requests.append((name, threads))
        return model

    class FakeSilero(Voice):
        def set_sample_rate(self, rate):
            assert rate == 16000

    class Source(io.BytesIO):
        def read(self, n):
            # The startup line and warm pass precede capture of any timing sample.
            assert output.getvalue().startswith("{") and len(model.seen) >= 1
            return super().read(n)

    silence = SimpleNamespace(SileroVADAnalyzer=FakeSilero, __file__="fake.py")
    monkeypatch.setitem(sys.modules, "pipecat.audio.vad", SimpleNamespace(silero=silence))
    monkeypatch.setitem(sys.modules, "workers.check_speech", SimpleNamespace(decoder=load))
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "fake")
    monkeypatch.setattr(study, "sha", lambda path: study.PIN if path == study.RECOGNIZE else "fake")
    stream = block() * 16
    output = io.StringIO()
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=Source(stream)))
    monkeypatch.setattr(sys, "stdout", output)
    study.worker("original", 1)
    ready, start, partial, final = map(json.loads, output.getvalue().splitlines())
    assert requests == [("v2", 1)] and ready["recognize"] == study.PIN
    assert start == ["start", "", FRAME] and partial == ["partial", "heard", 16 * FRAME]
    assert final["stream_sha256"] == study.digest(stream) and len(final["jobs"]) == 1
    assert len(model.seen) == 2 and not model.seen[0].any()


def test_single_element_vad_matches_the_installed_decoder():
    class ArrayVoice:
        def voice_confidence(self, data):
            return np.array([[float(any(data))]], dtype=np.float32)

    report = study.exercise(io.BytesIO(block() * 12), Model(), ArrayVoice(), io.StringIO(), "original")
    assert [r["confidence"] for r in report["frames"]] == [1.0] * 12
    json.dumps(report)
