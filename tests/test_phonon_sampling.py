"""No checked-in recordings, model weights, native voice or network resources."""

import csv
import json
import sys
import zipfile
from collections import Counter
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from bench import flash_pauses as shared
from bench import phonon_sampling as probe


def test_schedule_is_fully_balanced():
    rows = probe.schedule()
    assert rows == probe.schedule() and len(rows) == 74
    assert [r["seq"] for r in rows] == list(range(1, 75))
    assert [r["item"] for r in rows[:2]] == [0, 0]
    positions = Counter()
    for i in range(1, 25):
        group = [r for r in rows if r["item"] == i]
        assert len(group) == (4 if i <= 12 else 2)
        assert len({(r["form"], r["temperature"]) for r in group}) == len(group)
        for j, r in enumerate(group):
            assert not r["warmup"]
            assert shared.comma(r["text"]) == shared.comma(shared.TARGETS[i])
            assert (r["text"] == shared.TARGETS[i]) == (r["form"] == "original")
            positions[len(group), j, r["temperature"], r["form"]] += 1
    assert all(count == 12 // key[0] for key, count in positions.items())


class FakeVoice:
    sample_rate, device, quant = 24000, "cpu", "q8_0"

    def synth(self, text):
        assert text == "Warm up."

    def stream(self, text):
        assert isinstance(text, str)
        return nullcontext(iter((np.full(2048, 0.125), np.full(64, -0.25))))


def test_control_uses_exact_production_arguments(tmp_path):
    calls = []
    fake = SimpleNamespace(
        __version__="0.9.0",
        set_num_threads=lambda t: calls.append(t),
        get_num_threads=lambda: 2,
        TTS=lambda *a, **k: calls.append((a, k)) or FakeVoice(),
    )
    models = dict(probe.voices(fake))
    args = (str(probe.MODEL.resolve()),)
    settings = dict(lang="en", device="cpu", quant="q8_0")
    assert calls == [2, (args, settings), (args, dict(**settings, temperature=0.0))]
    p = tmp_path / "test.flac"
    info = probe.measure(models[0.3], "Test.", p)
    assert 0 <= info["first_ms"] == info["ready_ms"] <= info["done_ms"]
    assert info["duration_ms"] == 88
    x, rate = sf.read(p, dtype="int16")
    assert rate == 24000 and x.tolist() == [4095] * 2048 + [-8191] * 64


@pytest.mark.parametrize("blocks", [[], [b""], [b"x"], [b"\x8c\x00"]])
def test_missing_malformed_or_silent_never_pass(tmp_path, blocks):
    audio = SimpleNamespace(chunks=lambda _: iter(blocks))
    with pytest.raises(ValueError):
        probe.measure(audio, "Test", tmp_path / "none.flac")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("event", ["connect", "getaddrinfo", "bind", "sendto"])
def test_no_network(event):
    with pytest.raises(RuntimeError):
        probe.offline("socket." + event, ())


def study(folder):
    folder.mkdir()
    spec = dict(offers=probe.schedule())
    (folder / "plan.json").write_bytes(shared.data(spec))
    (folder / "attempt.json").write_text("{}\n")
    (folder / "runtime.json").write_text("{}\n")
    speakers = {t: probe.original_audio()(None, FakeVoice()) for t in probe.TEMPS}
    probe.render(folder, spec, speakers)
    (folder / "receipt.json").write_bytes(shared.data(probe.receipt(folder)))
    return spec


def test_blind_listening_and_pair_counts(tmp_path):
    folder, panel = tmp_path / "run", tmp_path / "panel"
    spec = study(folder)
    rows = probe.checked(folder, spec)
    records = shared.packet(folder, rows, panel, verify=False)
    assert len(records) == len({r["uid"] for r in records}) == 72
    assert all(tuple(r) == shared.HEADERS and "—" not in r["question"] for r in records)
    for r in records:
        r.update(listened="yes", note="Synthetic tone for test", **dict.fromkeys(shared.ERRORS, "no"))
    miss = next(
        r for r in rows if r["item"] == 1 and r["temperature"] == 0.3 and r["form"] == "original"
    )
    next(r for r in records if r["uid"] == miss["uid"])["insertion"] = "yes"
    shared.save(panel / "graded.csv", records)
    shared.grade(folder, rows, panel)
    summary = list(probe.summarize(rows))
    assert len(summary) == 6 and sum(r["accepted"] for r in summary) == 71
    pairs = list(probe.paired(rows))
    assert Counter(r["change"] for r in pairs) == {"form": 24, "temperature": 36}
    assert Counter(r["delta"] for r in pairs) == {1: 2, 0: 58}
    with (panel / "graded.csv").open(newline="") as f:
        bad = list(csv.DictReader(f))
    bad[0]["question"] = "Changed"
    (panel / "graded.csv").unlink()
    shared.save(panel / "graded.csv", bad)
    with pytest.raises(ValueError):
        shared.grade(folder, rows, panel)
    (folder / "take-003.flac").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Inconsistent"):
        probe.checked(folder, spec)


def test_incomplete_stream_stops_and_retains_failure(tmp_path):
    voice = SimpleNamespace(chunks=lambda _: iter(()))
    with pytest.raises(ValueError):
        probe.render(tmp_path, dict(offers=probe.schedule()), {0.3: voice})
    events = [json.loads(line) for line in (tmp_path / "offers.jsonl").read_text().splitlines()]
    assert [r["state"] for r in events] == ["begin", "failed"]
    assert all(r["seq"] == 1 for r in events)
    assert not (tmp_path / "receipt.json").exists()


def test_preflight_only_uses_pinned_files_and_private_child(monkeypatch, tmp_path):
    from scripts import models

    monkeypatch.chdir(tmp_path)
    for file in [
        *map(Path, probe.METHOD),
        probe.PYTHON,
        *(probe.PACKAGE / f for f in ("__init__.py", "__init__.pyi", "_ptts.abi3.so")),
    ]:
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_bytes(b"synthetic")
    stub = probe.PACKAGE / "__init__.pyi"
    signature = "class TTS:\n    def __init__(self, temperature=0.3, seed=4242424242424242): ...\n"
    stub.write_text(signature.replace("0.3", "0.1"))
    with pytest.raises(ValueError, match="sampling defaults"):
        probe.sampler_defaults()
    stub.write_text(signature)
    probe.MODEL.mkdir(parents=True)
    fake = probe.MODEL / "weight"
    fake.write_bytes(b"synthetic")
    monkeypatch.setattr(models, "PHONON", {"weight": probe.sha(fake)})
    folder = tmp_path / "run"
    probe.main(folder, "plan")
    fake.write_bytes(b"changed")
    with pytest.raises(ValueError, match="weights"):
        probe.main(folder, "run")
    fake.write_bytes(b"synthetic")

    def intercepted(command, *, env, check, timeout):
        assert command[:3] == [probe.PYTHON, "-I", "-B"]
        assert env["HF_HUB_OFFLINE"] == "1" and all("KEY" not in k for k in env)
        assert check and timeout > 0
        raise RuntimeError("child blocked")

    monkeypatch.setattr(probe.subprocess, "run", intercepted)
    with pytest.raises(RuntimeError, match="child blocked"):
        probe.main(folder, "run")
    assert (folder / "attempt.json").is_file()
    with pytest.raises(FileExistsError, match="Never replace"):
        probe.main(folder, "run")


def test_simulated_complete_run_without_native_models(monkeypatch, tmp_path):
    monkeypatch.setattr(probe, "MODEL", tmp_path / "fake-voice")
    monkeypatch.setattr(probe, "PACKAGE", tmp_path / "fake-runtime")
    monkeypatch.setenv("NON_SECRET_TEST_FIELD", "discard-this")
    probe.MODEL.mkdir()
    weight = probe.MODEL / "fixture"
    weight.write_bytes(b"synthetic-only")
    spec = dict(offers=probe.schedule(), weights={"fixture": probe.sha(weight)})
    monkeypatch.setattr(probe, "plan", lambda: spec)
    fake = SimpleNamespace(
        __version__="0.9.0",
        __file__=str(probe.PACKAGE / "__init__.py"),
        set_num_threads=lambda t: None,
        get_num_threads=lambda: 2,
        TTS=lambda *a, **k: FakeVoice(),
    )
    monkeypatch.setitem(sys.modules, "ptts", fake)
    monkeypatch.setattr(probe, "METHOD", ("workers/local.py",))
    folder, panel, dest = (tmp_path / key for key in ("rendered", "blind", "scored"))

    def simulate(command, **kwargs):
        assert command[-1] == folder.resolve() and "NON_SECRET_TEST_FIELD" not in kwargs["env"]
        probe.child(command[-1])

    monkeypatch.setattr(probe.subprocess, "run", simulate)
    probe.main(folder, "plan")
    probe.main(folder, "run")
    probe.main(folder, "export", panel)
    with (panel / "review.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r.update(listened="yes", note="Synthetic test", **dict.fromkeys(shared.ERRORS, "no"))
    shared.save(panel / "graded.csv", rows)
    probe.main(folder, "score", panel, dest)
    with (dest / "offers.csv").open(newline="") as f:
        result = list(csv.DictReader(f))
    assert len(result) == 74 and sum(r["accepted"] == "True" for r in result) == 72
    with zipfile.ZipFile(dest / "method.zip") as z:
        assert set(z.namelist()) == {
            "workers/local.py",
            "plan.json",
            "attempt.json",
            "runtime.json",
            "offers.jsonl",
            "receipt.json",
        }
    (folder / "offers.jsonl").write_text("{}\n")
    with pytest.raises(ValueError, match="Receipt"):
        probe.checked(folder, spec)
