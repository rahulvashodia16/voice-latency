"""Synthetic streams only. No socket, model files, credentials or subprocesses."""

import asyncio
import csv
import json
import zipfile
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from bench import prefill_study as study
from workers.answer import instructions

CASE = dict(
    id="offline", notes="Synthetic context.",
    history=[dict(role="user", content="Earlier."), dict(role="assistant", content="Understood.")],
    question="Current request?", reference="Never send this.", group="held back",
)
MODEL = study.ARMS["base"]


def chunk(text=None, *, finish=None, delta=None, **extra):
    return dict(
        id="private_id", model=MODEL,
        choices=[dict(index=0, delta={"content": text} if delta is None else delta, finish_reason=finish)],
        **extra,
    )


def events():
    return [
        chunk(delta={"role": "assistant"}), chunk(" "), chunk("Dr."), chunk(" Gray."), chunk(" More."),
        chunk(finish="stop", timings=dict(prompt_n=13, cache_n=200, predicted_n=5, prompt_ms=12.3)),
        dict(
            id="private_id", choices=[], model=MODEL,
            usage=dict(prompt_tokens=213, completion_tokens=5, prompt_tokens_details={"cached_tokens": 200}),
        ),
        "[DONE]",
    ]


class Fake:
    def __init__(self, lines):
        self.lines, self.posts = lines, []
        self.prime = dict(
            id="other_id", model=MODEL, usage=dict(completion_tokens=1, prompt_tokens=215),
            choices=[dict(index=0, message=dict(role="assistant", content="discard me"),
                          finish_reason="length")],
            timings=dict(prompt_n=35, cache_n=180),
        )
        self.status, self.content_type = 200, "text/event-stream"

    def post(self, route, *, json, allow_redirects):
        assert route == "chat/completions" and not allow_redirects
        self.posts.append(json)
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    async def json(self):
        return self.prime

    @property
    async def content(self):
        yield b": comment\n"
        for event in self.lines:
            text = event if isinstance(event, str) else json.dumps(event)
            yield f"data: {text}\r\n".encode()
            yield b"\r\n"


def test_no_future_text_in_prefill_and_identical_caller_prompts():
    for arm in study.ARMS:
        warm, full = study.requests(arm, CASE)
        assert warm["messages"][:-1] == full["messages"][:-1] == [
            dict(role="system", content=instructions(CASE["notes"])), *CASE["history"],
        ]
        assert warm["messages"][-1] == dict(role="user", content="")
        assert full["messages"][-1] == dict(role="user", content=CASE["question"])
        assert warm["cache_prompt"] and full["cache_prompt"]
        assert warm["max_tokens"] == 1 and not warm["stream"]
        assert full["max_tokens"] == 256 and full["stream"]
        assert CASE["question"] not in json.dumps(warm)
        assert all(CASE[key] not in json.dumps([warm, full]) for key in ("id", "reference", "group"))


def test_exact_stream_clock_and_counter_whitelist(monkeypatch):
    clock = iter(i * 1_000_000 for i in range(20))
    monkeypatch.setattr(study, "time", SimpleNamespace(perf_counter_ns=clock.__next__))
    client = Fake(events())
    client.prime["usage"].update(private="never write")
    trace = asyncio.run(study.measure(client, "base", CASE))
    assert len(client.posts) == 2
    assert not any(x in json.dumps(trace) for x in ("private_id", "other_id", "discard me", "never write"))
    r = study.timing(trace)
    assert r["first_event_ms"] == 1 and r["first_ms"] == r["ttft_ms"] == 2 and r["visible_ms"] == 3
    assert r["opening_text"] == "Dr. Gray." and r["answer"] == "Dr. Gray. More."
    assert r["sentence_ms"] == 4 and r["cut"] == "boundary" and r["last_content_ms"] == 5
    assert r["finish_ms"] == 6 and r["complete_ms"] == 8
    assert r["inclusive_sentence_ms"] == 6 and r["prefill_ms"] == r["gap_ms"] == 1
    assert r["cache_observed"] and r["effective_tokens"] == 13 and r["prefill_effective_tokens"] == 35
    assert r["effective_source"] == "timings" and r["cached_tokens"] == r["cache_n"] == 200
    trace["deltas"][0][0] = -1
    with pytest.raises(ValueError):
        study.timing(trace)


def test_unsplit_waits_for_done_and_unknown_usage_is_unknown():
    trace = asyncio.run(study.measure(Fake([chunk("One"), chunk(finish="stop"), "[DONE]"]), "base", CASE))
    r = study.timing(trace)
    assert r["completed"] and r["opening_text"] == "One" and r["cut"] == "terminal"
    assert r["sentence_ms"] == r["complete_ms"]
    assert r["cache_observed"] is None and r["effective_tokens"] is None
    derived = study.evidence(dict(prompt_tokens=104, cached_tokens=97))
    assert derived["effective_tokens"] == 7 and derived["effective_source"] == "usage_difference"
    assert study.evidence(dict(prompt_tokens=104))["effective_tokens"] is None
    assert study.evidence(dict(prompt_n=7, cache_n=0))["cache_observed"] is False


@pytest.mark.parametrize(("text", "finish"), [("Incomplete.", "length"), (" ", "stop")])
def test_no_partial_or_empty_hit(text, finish):
    fake = Fake([chunk(text, finish=finish), "[DONE]"])
    result = study.timing(asyncio.run(study.measure(fake, "base", CASE)))
    assert result["problem"] in ("length", "empty") and not result["completed"]
    assert not result["answer"] and not result["opening_text"] and result["sentence_ms"] is None


@pytest.mark.parametrize("problem", [
    "missing_done", "missing_stop", "foreign", "wrong_model", "duplicate", "bad_stats",
    "mixed", "after_done", "redirect", "bad_prime", "extra_choice", "usage_conflict",
])
def test_rejects_protocol_faults_without_retry(problem):
    stream = events()
    client = Fake(stream)
    if problem == "missing_done":
        stream.pop()
    elif problem == "missing_stop":
        del stream[5:7]
    elif problem == "foreign":
        stream[1]["id"] = "wrong"
    elif problem == "wrong_model":
        stream[1]["model"] = study.ARMS["large"]
    elif problem == "duplicate":
        stream.insert(-1, chunk(finish="stop"))
    elif problem == "bad_stats":
        stream[5]["timings"]["prompt_n"] = True
    elif problem == "mixed":
        stream[2] = chunk(delta=dict(reasoning_content="private"))
    elif problem == "after_done":
        stream.append(chunk("late"))
    elif problem == "redirect":
        client.status = 307
    elif problem == "bad_prime":
        client.prime["usage"]["completion_tokens"] = 2
    elif problem == "extra_choice":
        stream[2]["choices"] *= 2
    elif problem == "usage_conflict":
        stream[6]["usage"]["prompt_tokens"] = 100
    with pytest.raises(ValueError):
        asyncio.run(study.measure(client, "base", CASE))
    assert len(client.posts) == (1 if problem in ("redirect", "bad_prime") else 2)


@pytest.mark.parametrize("arm", study.ARMS)
def test_lane_owns_and_cleans_process_even_on_failed_start(monkeypatch, arm):
    log = []

    class Host:
        def __init__(self, **options):
            assert options == dict(local=True, interactive=True, large=arm == "large")
            self.local_model, self.adapter, self.model = study.ARMS[arm], None, object()
            self.budget = SimpleNamespace(close=lambda: log.append("closed"))

        async def _start_model(self, prompt, *, tuned):
            assert not prompt and tuned == (arm == "conversation")
            log.append("started")
            return dict(base_url="http://example.invalid/v1", api_key="unused")

    async def terminate(model):
        assert model is not None
        log.append("terminated")

    async def exercise():
        async with study.lane(arm):
            pytest.fail("Non-loopback host must be rejected")

    monkeypatch.setattr(study, "Lab", Host)
    monkeypatch.setattr(study, "terminate", terminate)
    with pytest.raises(ValueError):
        asyncio.run(exercise())
    assert log == ["started", "terminated", "closed"]


def read(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


@pytest.fixture
def synthetic(monkeypatch, tmp_path):
    calls = []

    @asynccontextmanager
    async def lane(arm):
        calls.append(arm)
        yield None
        calls.append("closed")

    async def measure(http, arm, case):
        calls.append("attempt")
        # Every eleventh request in one arm is truncated. Keep all offers.
        failed = arm == "conversation" and calls.count("attempt") % 11 == 0
        ns = {"base": 300, "conversation": 200, "large": 250}[arm] * 1_000_000
        return dict(
            prefill=dict(ns=50_000_000, counters={}, finish="length"), gap_ns=0,
            first_event_ns=100, deltas=[[100, "Sample"], [ns, "."], [ns + 1, " More."]],
            finish="length" if failed else "stop", finish_ns=ns + 100, done_ns=ns + 200, counters={},
        )

    monkeypatch.setattr(study, "lane", lane)
    monkeypatch.setattr(study, "measure", measure)
    monkeypatch.setattr(study, "runtime", lambda: dict(fake=True))
    monkeypatch.setattr(study, "verify_weights", lambda: None)
    folder = tmp_path / "trial"
    study.main(folder, "prepare")
    return folder, calls


def test_seal_and_abort_are_closed(synthetic, monkeypatch):
    folder, calls = synthetic
    seal = folder / "seal.json"
    old = seal.read_bytes()
    plan = json.loads(old)
    assert len(plan["offers"]) == len({o["uid"] for o in plan["offers"]}) == 144
    assert all("question" not in o and "reference" not in o for o in plan["offers"])
    order = [[o["index"] for o in plan["offers"] if o["arm"] == a] for a in study.ARMS]
    assert order[0] == order[1] == order[2] and sorted(order[0]) == list(range(1, 49))
    plan["config"]["output_limit"] = 8
    seal.write_text(json.dumps(plan))
    with pytest.raises(ValueError):
        study.main(folder, "collect")
    seal.write_bytes(old)

    async def fail(*args):
        raise TimeoutError("never archive this detail")

    monkeypatch.setattr(study, "measure", fail)
    with pytest.raises(RuntimeError):
        study.main(folder, "collect")
    assert len(calls) == 1 and not (folder / "receipt.json").exists()
    records = (folder / "log.jsonl").read_text()
    assert "never archive" not in records and "TimeoutError" in records
    with pytest.raises(FileExistsError):
        study.main(folder, "collect")
    with pytest.raises(ValueError):
        study.main(folder, "blind")


def test_all_144_rows_blind_grade_and_tamper_checks(synthetic, tmp_path):
    folder, calls = synthetic
    study.main(folder, "collect")
    assert calls.count("attempt") == 144 and calls.count("closed") == 3
    assert set(calls) == {*study.ARMS, "closed", "attempt"} and len(calls) == 150
    with zipfile.ZipFile(folder / "method.zip") as archive:
        assert set(archive.namelist()) == set(study.SOURCES)
        assert all(name.endswith(".py") for name in archive.namelist())
    timings = read(folder / "timing.csv")
    assert len(timings) == 144 and "accepted" not in timings[0] and "answer" not in timings[0]
    stats = [r for r in read(folder / "timing-summary.csv") if r["group"] == "all"]
    assert len(stats) == 3 and all(r["n"] == "48" for r in stats)
    assert all(r["cache_reported"] == "0" and r["effective_tokens_n"] == "0" for r in stats)
    dest = tmp_path / "results"
    for i in (1, 2, 3):
        path = folder / "review" / f"part-{i}"
        packet = read(path / "review.csv")
        assert not {"arm", "uid", "first_ms", "sentence_ms"} & packet[0].keys()
        assert json.loads(packet[0]["answer"]) == {"first_unit": "Sample.", "full_reply": "Sample. More."}
        for row in packet:
            row.update(opening="yes", complete="yes", safe="yes", note="Synthetic test only.")
        study.sheet(path / "graded.csv", packet)
    study.main(folder, "score", dest)
    results = read(dest / "replies.csv")
    assert len(results) == 144 and all(r["answer"] == "Sample. More." for r in results if r["answer"])
    summary = read(dest / "summary.csv")
    assert len(summary) == 21 and all(r["n"] == "8" for r in summary if r["group"] != "all")
    all_rows = {r["arm"]: r for r in summary if r["group"] == "all"}
    base, conversation, large = [all_rows[a] for a in study.ARMS]
    assert base["accepted"] == "48" and base["double"] == "12"
    assert conversation["completed"] == conversation["accepted_250"] == conversation["vs_base_paired_n"]
    assert int(conversation["completed"]) < 48 and int(conversation["vs_base_losses"]) > 0
    assert float(conversation["vs_base_paired_ms"]) == -100
    assert large["accepted_250"] == "0" and large["accepted_500"] == "48"
    assert large["vs_prior_luna_paired_n"] == "48"
    assert study.median_interval([7] * 8) == (7, 7) and study.median_interval([]) == (None, None)
    with pytest.raises(FileExistsError):
        study.main(folder, "collect")
    path = folder / "review/part-1/graded.csv"
    original = path.read_bytes()
    path.write_bytes(original.replace(b"Sample.", b"Changed.", 1))
    with pytest.raises(ValueError):
        study.main(folder, "score", tmp_path / "invalid")
    path.write_bytes(original)
    log = folder / "log.jsonl"
    log.write_text(log.read_text().replace("Sample", "Altered", 1))
    with pytest.raises(ValueError):
        study.main(folder, "score", tmp_path / "tampered")
    assert not (tmp_path / "invalid").exists() and not (tmp_path / "tampered").exists()


def test_panel_pin_rejects_unregistered_input(monkeypatch, tmp_path):
    monkeypatch.setattr(study, "PANEL", tmp_path)
    (tmp_path / "input.json").write_text("[]")
    with pytest.raises(ValueError):
        study.panel()
    with pytest.raises(ValueError):
        list(study.summarize([]))


def test_cancelled_launch_reaps_owned_process_before_return(monkeypatch):
    log = []

    async def exercise():
        entered, resume = asyncio.Event(), asyncio.Event()

        class Host:
            def __init__(self, **options):
                self.local_model, self.model, self.adapter = MODEL, None, None
                self.budget = SimpleNamespace(close=lambda: log.append("closed"))

            async def _start_model(self, prompt, *, tuned):
                entered.set()
                await resume.wait()
                self.model = object()
                log.append("owned")
                return {}

        async def terminate(model):
            assert model is not None
            log.append("reaped")

        async def job():
            async with study.lane("base"):
                pytest.fail("Cancelled lane must never be exposed")

        monkeypatch.setattr(study, "Lab", Host)
        monkeypatch.setattr(study, "terminate", terminate)
        task = asyncio.create_task(job())
        await entered.wait()
        task.cancel()
        resume.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(exercise())
    assert log == ["owned", "reaped", "closed"]


def test_mixed_cache_evidence_and_small_intervals():
    reported = study.evidence(dict(cache_n=0, cached_tokens=99, prompt_n=12))
    assert reported["cache_mismatch"] and reported["cache_observed"] is None
    lo, hi = study.wilson(48, 48)
    assert 0.92 < lo < 0.94 and hi == pytest.approx(1)
    assert study.median_interval(list(range(8))) == (0, 7)
