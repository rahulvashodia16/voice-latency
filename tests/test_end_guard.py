"""No end decision can come from a preview or a cached confidence score."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bench import paired
from control import app
from workers.adaptive import Adaptive
from workers.end_guard import defer_force
from workers.voice_input import Input


@pytest.mark.parametrize(
    "scores", [(), (1.0,), (1.0, None), (1, "1"), (0, True), (1, float("nan")), (1, 0.989999), (1, 1.1)]
)
def test_short_tail_requires_usable_last_score(scores):
    assert defer_force(2, scores, 259, 100)
    assert not defer_force(2, scores, 260, 100)


@pytest.mark.parametrize("covered_ms", [None, 99, 100, 101, 259])
def test_coverage_unconditional(covered_ms):
    assert defer_force(2, (0.6, 0.99), covered_ms, 100) == (covered_ms is None or covered_ms < 100)


def test_paired_changes_one_switch():
    args = paired.parser().parse_args(["demo", "run", "--arms", "combined", "guarded"])
    a, b = (vars(paired.config(args, arm)) for arm in args.arms)
    assert not a["guard_last_word"] and b["guard_last_word"]
    assert {key for key in b if a[key] != b[key]} == {"out", "guard_last_word"}


def test_controller_validates_guard():
    with pytest.raises(SystemExit):
        app.main(["--cloud", "--guard-last-word"])
    with patch.object(app, "serve") as serve:
        app.main(["--cloud", "--strategy", "assisted", "--guard-last-word"])
        assert serve.await_args.kwargs["guard_last_word"] is True


@pytest.mark.parametrize("mode,enabled", [("hybrid", True), ("openai", True), ("assisted", "true")])
def test_incompatible_spec(mode, enabled):
    with pytest.raises(ValueError, match="guard"):
        Adaptive(
            None,
            MagicMock(),
            {"cloud_strategy": mode, "eagerness": "high", "experiment": {"guard_last_word": enabled}},
            None,
        )


class Feed(Input):
    offset_ms = 40

    def update(self, *, end=None, score=0.3, event="Update", text="Is that right?", local=False):
        data = dict(
            event=event,
            turn_index=1,
            transcript=text,
            audio_window_end=end,
            end_of_turn_confidence=0.60,
            words=[{"confidence": s} for s in (1.0, 1.0, score)],
        )
        self.emit(data, source="local" if local else "primary")


async def processed(worker, task):
    async with asyncio.timeout(3):
        while worker.input.inbox.qsize() or worker.input._hints:
            if task.done():
                raise AssertionError(task.result())
            await asyncio.sleep(0)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "decision", ["regular", "defer", "credible", "late", "native", "correct", "missing"]
)
async def test_guard_only_delays_a_manual_request(monkeypatch, decision):
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "unused")
    worker = Adaptive(
        None,
        MagicMock(),
        {
            "cloud_strategy": "adaptive",
            "eagerness": "high",
            "experiment": {"guard_last_word": decision != "regular", "native_end": decision == "native"},
        },
        None,
    )
    worker.input = mic = Feed(None, MagicMock(), None)
    worker.propose = MagicMock()
    mic.send, mic.force = AsyncMock(), AsyncMock(return_value=True)
    mic.update(event="StartOfTurn", text="")
    stream = worker.events()
    assert await anext(stream) == ("start", "")
    task = asyncio.create_task(anext(stream))
    try:
        mic.update(end=0.20, score=0.993 if decision in {"credible", "native"} else 0.74)
        await processed(worker, task)
        # 100 ms of activity followed by 200 ms of quiet.
        await worker.send((b"\x20\x10" * 8 + b"\xe0\xef" * 8) * 100 + bytes(6400))
        mic.force.assert_not_awaited()
        await worker.send(bytes(640))
        if decision in {"regular", "credible"}:
            mic.force.assert_awaited_once_with(1)
        else:
            mic.force.assert_not_awaited()
            await worker.send(bytes(3200))
            mic.force.assert_not_awaited()
            if decision == "native":
                assert not any(
                    c.args[0] == "manual_end_deferred" for c in worker.trace.log.call_args_list
                )
            else:
                assert (
                    sum(c.args[0] == "manual_end_deferred" for c in worker.trace.log.call_args_list) == 1
                )
            if decision == "defer":
                mic.update(end=0.39, score=1.0, local=True)
            if decision == "missing":
                mic.update(end=0.39, text="")
                mic.update(end=None, score=1.0)
            elif decision == "late":
                mic.update(end=0.30)
            elif decision == "correct":
                mic.update(end=0.21, score=0.995, text="Is that left?")
            await processed(worker, task)
            await worker.send(bytes(640))
            if decision in {"late", "correct"}:
                mic.force.assert_awaited_once_with(1)
            else:
                mic.force.assert_not_awaited()
        assert not worker.permission and not worker.final and not worker.history
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await stream.aclose()
        worker.clear()
