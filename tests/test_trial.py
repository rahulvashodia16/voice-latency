import json
from types import SimpleNamespace

import pytest

from bench import trial
from bench.recognition import compare


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setattr(trial, "code_paths", lambda _: [])
    f = tmp_path / "input.json"
    scenario = dict(turns=[dict(file="a.wav"), dict(file="b.wav")])
    (tmp_path / "a.wav").write_bytes(b"a")
    (tmp_path / "b.wav").write_bytes(b"b")
    f.write_text(json.dumps(scenario))
    args = SimpleNamespace(
        input=f,
        out=tmp_path / "out",
        strategy="adaptive",
        worker=["pipecat", "livekit"],
        separate=True,
        only=None,
        resume=False,
    )
    args.out.mkdir()
    return args, scenario


def test_startup_and_retries_preserved_without_environment_values(config, monkeypatch):
    args, scenario = config
    monkeypatch.setenv("OPENAI_API_KEY", "never-include-this")
    j = trial.Journal(args, scenario)
    j.failed(OSError("never-include-this"))
    j.begin("livekit-01")
    j.failed(TimeoutError("never-include-this"))
    args.resume = True
    k = trial.Journal(args, scenario)
    assert k.previous_misses == {"livekit-01"}
    k.begin("livekit-01")
    plan, events = trial.load_plan(args.out)
    assert len(plan["calls"]) == 4
    assert [e["state"] for e in events] == [
        "planned",
        "interrupted",
        "started",
        "failed",
        "resume",
        "started",
    ]
    assert "never-include-this" not in json.dumps((plan, events))
    assert events[-1]["label"] == "livekit-01"


def test_trial_incompatible_source_or_setting(config):
    args, scenario = config
    trial.Journal(args, scenario)
    args.resume = True
    args.pcm = True
    with pytest.raises(ValueError, match="Incompatible"):
        trial.Journal(args, scenario)
    args.pcm = None
    (args.input.parent / "b.wav").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Incompatible"):
        trial.Journal(args, scenario)


def test_trial_changed_denominator_detected(config):
    args, scenario = config
    j = trial.Journal(args, scenario)
    plan, _ = trial.load_plan(args.out)
    del plan["calls"]["livekit-02"]
    (j.path / "plan.json").write_text(json.dumps(plan))
    with pytest.raises(ValueError, match="Changed trial"):
        trial.load_plan(args.out)


def test_recognition_split_miss_and_revision():
    row = dict(events=[])
    assert compare(row, "This example.", 920)["edits"] == 2
    row["events"].append(dict(event="Update", text="This", time_ms=100))
    row["events"].append(dict(event="EndOfTurn", text="This", time_ms=510))
    row["events"].append(dict(event="EndOfTurn", text="example.", time_ms=1400))
    metrics = compare(row, "This example.", 920)
    assert metrics["edits"] == 0
    assert metrics["first_exact_final_ms"] is None
    assert metrics["early_ends"] == 1 and metrics["ends"] == 2
    assert metrics["final_ms"] == 480


def test_resume_verifies_retained_files_before_admission(config):
    args, scenario = config
    j = trial.Journal(args, scenario)
    j.begin("pipecat-01")
    output = args.out / "pipecat-01.json"
    output.write_text("{}")
    output.with_suffix(".flac").write_bytes(b"original")
    j.saved(output)
    args.resume = True
    trial.Journal(args, scenario)
    output.with_suffix(".flac").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Changed recording"):
        trial.Journal(args, scenario)
    output.with_suffix(".flac").unlink()
    with pytest.raises(ValueError, match="Changed recording"):
        trial.Journal(args, scenario)


def test_resume_rejects_unregistered_output(config):
    args, scenario = config
    trial.Journal(args, scenario)
    args.resume = True
    (args.out / "pipecat-01.json").write_text("{}")
    with pytest.raises(ValueError, match="Unregistered"):
        trial.Journal(args, scenario)


def test_local_trial_binds_server_and_adapter_without_machine_paths(config, monkeypatch):
    args, scenario = config
    server = args.out / "server"
    server.write_bytes(b"build")
    monkeypatch.setattr(trial.shutil, "which", lambda _: str(server))
    args.cloud = args.large = args.tuned = False
    args.concise = True
    args.adapter = args.out / "trained.gguf"
    args.adapter.write_bytes(b"adapter")
    trial.Journal(args, scenario)
    plan, _ = trial.load_plan(args.out)
    settings = plan["settings"]
    assert settings["local"] and settings["strategy"] == "local"
    assert settings["adapter_sha256"] == trial.sha(args.adapter)
    assert settings["server_sha256"] == trial.sha(server)
    assert str(args.out) not in json.dumps(plan)
    args.resume = True
    args.adapter.write_bytes(b"other")
    with pytest.raises(ValueError, match="Incompatible"):
        trial.Journal(args, scenario)


@pytest.mark.parametrize("crash", [True, False])
def test_partial_offer_survives_crash_never_promoted_on_resume(config, crash):
    args, scenario = config
    j = trial.Journal(args, scenario)
    j.begin("livekit-02")
    file = args.out / "livekit-02.flac"
    file.write_bytes(b"unfinished")
    if not crash:
        j.failed(OSError("encoding failure"))
    args.resume = True
    again = trial.Journal(args, scenario)
    assert again.previous_misses == {"livekit-02"}
    _, records = trial.load_plan(args.out)
    assert [e["files"] for e in records if e["state"] == "incomplete_files"] == [
        {".flac": trial.sha(file)}
    ]
    assert not any(e["state"] == "recorded" for e in records)
    file.write_bytes(b"replaced")
    with pytest.raises(ValueError, match="Changed incomplete"):
        trial.Journal(args, scenario)
