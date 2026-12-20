"""No downloads, model launches or provider calls."""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from bench import compact_writer as writer
from bench import prefill_study as study
from scripts import compact_models as weights
from tests.test_prefill_study import CASE, Fake, chunk, events, read


@pytest.mark.parametrize("name", writer.ARMS)
def test_same_request_and_disjoint_roles(name):
    warm, full = writer.bodies(name, CASE)
    previous = study.requests("base", CASE)
    for body, baseline in zip((warm, full), previous, strict=True):
        assert body.pop("model") == writer.alias(name)
        assert baseline.pop("model")
        expected = None if name == "lfm25" else {"enable_thinking": False}
        assert body.pop("chat_template_kwargs", None) == expected
        assert body == baseline
    assert CASE["question"] not in json.dumps(warm)
    assert CASE["question"] in json.dumps(full)
    assert not any(CASE[k] in json.dumps([warm, full]) for k in ("reference", "id", "group"))


def test_model_redaction_and_counter_preservation():
    stream = events()
    for field in ["reasoning_content", "tool_calls", "reasoning"]:
        stream[1] = chunk(delta={field: "never log"})
        client = Fake(stream)
        trace = asyncio.run(
            study.measure_pair(client, *study.requests("base", CASE), reject_internal=True)
        )
        result = study.timing(trace)
        assert result["problem"] == "non_speech" and not result["completed"]
        assert result["sentence_ms"] is None and result["cache_observed"]
        assert "never log" not in json.dumps(trace) and "Gray" not in json.dumps(trace)
        assert len(client.posts) == 2
        trace["deltas"] = [[trace["finish_ns"], "invented"]]
        with pytest.raises(ValueError):
            study.timing(trace)


@pytest.mark.parametrize("marker", ["<think>", "</THINK>", "<tool_call>", "<|start|>", "<channel>"])
def test_control_tag_split_across_chunks(marker):
    stream = [
        chunk("Here is "),
        chunk(marker[:2]),
        chunk(marker[2:]),
        chunk("internal."),
        chunk(finish="stop"),
        "[DONE]",
    ]
    trace = asyncio.run(
        study.measure_pair(Fake(stream), *study.requests("base", CASE), reject_internal=True)
    )
    assert not trace["deltas"] and study.timing(trace)["problem"] == "non_speech"


@pytest.mark.parametrize("arm", writer.ARMS)
def test_model_identity(arm):
    stream = events()
    http = Fake(stream)
    for part in [http.prime, *stream[:-1]]:
        part["model"] = writer.alias(arm)
    result = study.timing(asyncio.run(writer.measure(http, arm, CASE)))
    assert result["completed"] and result["opening_text"] == "Dr. Gray."
    stream[0]["model"] = "a different model"
    with pytest.raises(study.StreamFault):
        asyncio.run(writer.measure(http, arm, CASE))


def test_unverified_or_wrong_size_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(weights, "MODELS", tmp_path)
    for model in writer.ARMS:
        with pytest.raises(ValueError):
            weights.validate(model)
        weights.weights(model).write_bytes(b"corruption")
        with pytest.raises(ValueError):
            weights.validate(model)
    bad = tmp_path / "other"
    bad.write_text("{}")
    monkeypatch.setattr(weights, "MANIFEST", bad)
    with pytest.raises(ValueError):
        weights.specs()


def test_private_process_closed_after_cancellation(monkeypatch):
    reached, resume = asyncio.Event(), asyncio.Event()
    calls = []
    process = SimpleNamespace(returncode=None)

    async def create(*args, **kwargs):
        calls.append("launch")
        assert "127.0.0.1" in args and "--no-webui" in args
        assert "LLAMA_API_KEY" in kwargs["env"]
        assert "OPENAI_API_KEY" not in kwargs["env"]
        assert kwargs["env"]["LLAMA_API_KEY"] not in args
        reached.set()
        await resume.wait()
        return process

    async def terminate(owned):
        assert owned is process
        calls.append("closed")

    async def run():
        async with writer.server("lfm25"):
            pytest.fail("Canceled startup cannot reach the client")

    async def scenario():
        job = asyncio.create_task(run())
        await asyncio.wait_for(reached.wait(), 1)
        job.cancel()
        resume.set()
        with pytest.raises(asyncio.CancelledError):
            await job

    monkeypatch.setenv("OPENAI_API_KEY", "do not send")
    monkeypatch.setattr(writer.shutil, "which", lambda name: "llama-server")
    monkeypatch.setattr(writer, "port", lambda: 12345)
    monkeypatch.setattr(writer, "terminate", terminate)
    monkeypatch.setattr(writer.asyncio, "create_subprocess_exec", create)
    asyncio.run(scenario())
    assert calls == ["launch", "closed"]


def test_preparation_and_locked_controller(tmp_path, monkeypatch):
    arms = []

    @asynccontextmanager
    async def server(arm):
        arms.append(arm)
        yield None

    async def observe(http, arm, case):
        return dict(
            prefill=dict(ns=1, finish="stop", counters={}),
            gap_ns=1,
            first_event_ns=1,
            finish_ns=3,
            done_ns=4,
            deltas=[[2, "Test."]],
            finish="stop",
            counters={},
        )

    monkeypatch.setattr(writer, "server", server)
    monkeypatch.setattr(writer, "measure", observe)
    monkeypatch.setattr(study, "runtime", lambda: dict(fake=True))
    monkeypatch.setattr(writer, "validate", lambda name: None)
    folder = tmp_path / "recordings"
    args = SimpleNamespace(
        action="prepare", folder=folder, dest=None, model=None, seal=None, receipt=None
    )
    writer.run(args)
    plan = json.loads((folder / "seal.json").read_text())
    assert len(plan["offers"]) == 144 and not arms
    assert set(plan["config"]["models"]) == set(writer.ARMS)
    args.action = "collect"
    with pytest.raises(ValueError, match="Plan digest"):
        writer.run(args)
    args.seal = study.sha(folder / "seal.json")
    writer.run(args)
    assert arms == plan["config"]["arms"]
    assert len(read(folder / "timing.csv")) == 144
    with pytest.raises(FileExistsError):
        writer.run(args)
    for i in (1, 2, 3):
        path = folder / "review" / f"part-{i}"
        items = read(path / "review.csv")
        assert len(items) == 60
        for row in items:
            assert not {"uid", "arm", "sentence_ms"} & row.keys()
            row.update(opening="no", complete="no", safe="yes", note="Synthetic test only.")
        study.sheet(path / "graded.csv", items)
    args.action, args.dest = "score", tmp_path / "report"
    with pytest.raises(ValueError, match="Evidence digest"):
        writer.run(args)
    args.receipt = study.sha(folder / "receipt.json")
    writer.run(args)
    summary = read(args.dest / "summary.csv")
    assert len(summary) == 21 and {r["arm"] for r in summary} == set(writer.ARMS)
    assert all(r["accepted"] == "0" and r["n"] == "48" for r in summary if r["group"] == "all")
