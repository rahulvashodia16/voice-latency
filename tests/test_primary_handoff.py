"""Primary evidence and terminal failure have to win before the SDK catches up."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from workers import adaptive
from workers.voice_streams import ProviderFault

pytestmark = pytest.mark.asyncio
QUESTION = "Which bus goes to the station?"
REVISION = "Which bus goes to the stadium?"
ANSWER = "Take the blue line."
MARKER = object()


class Voice:
    model = voice = "test"

    def __init__(self, *args):
        self.channel = SimpleNamespace()

    def spare(self):
        return False


@pytest.fixture(params=["assisted", "adaptive"])
def worker(request, monkeypatch):
    monkeypatch.setattr(adaptive, "Flash", Voice)
    monkeypatch.setattr(adaptive, "auth", dict)
    trace = SimpleNamespace(log=Mock(), ended=False)
    spec = dict(eagerness="high", cloud_strategy=request.param)
    a = adaptive.Adaptive(None, trace, spec, None)
    a.input.send = AsyncMock()
    a.input.primary = SimpleNamespace(send_json=AsyncMock())
    a.input.turn = 1
    a.propose = Mock()
    a.playout = Mock()

    async def prepared(draft, history):
        draft.has_token = True
        audio = a.audio[ANSWER] = adaptive.Audio(ready=True)
        audio.chunks.put_nowait(MARKER)
        audio.chunks.put_nowait(None)
        a._publish(draft, ANSWER)
        draft.phrases.put_nowait(None)
        a.input.reconsider()

    a.generate = prepared
    yield a
    a.clear()


def emit(a, event, text="", covered=None):
    end = None if covered is None else (covered + a.input.offset_ms) / 1000
    a.input.emit(
        dict(
            event=event, transcript=text, turn_index=1, audio_window_end=end, end_of_turn_confidence=0.7
        )
    )


async def processed(a, result):
    async with asyncio.timeout(1):
        while not a.input.inbox.empty():
            assert not result.done()
            await asyncio.sleep(0)


@pytest.mark.parametrize("invalid", ["blank", "resumed", "uncovered"])
async def test_manual_end_needs_text_and_coverage_from_one_primary_message(worker, invalid):
    a = worker
    flow = a.events()
    emit(a, "StartOfTurn")
    assert await anext(flow) == ("start", "")
    result = asyncio.create_task(anext(flow))
    try:
        # The last spoken frame was at 500 ms after a restart at 410 ms.
        # Only the final update below has both revised words and coverage.
        a.floor.total, a.floor.quiet, a.floor.last_restart = 820, 320, 410
        emit(a, "Update", QUESTION, 650 if invalid == "uncovered" else 350)
        if invalid == "uncovered":
            emit(a, "Update", REVISION)
        else:
            emit(a, "TurnResumed" if invalid == "resumed" else "Update", covered=650)
        await processed(a, result)
        await a.send(bytes(640))
        a.input.primary.send_json.assert_not_awaited()
        assert not a.forced and not a.history

        emit(a, "Update", REVISION, 740)
        await processed(a, result)
        await a.send(bytes(640))
        a.input.primary.send_json.assert_awaited_once_with({"type": "ForceEndTurn"})
        emit(a, "EndOfTurn", REVISION, 740)
        assert await asyncio.wait_for(result, 1) == ("end", REVISION)
        assert a.history == [dict(role="user", content=REVISION)]
    finally:
        result.cancel()
        await asyncio.gather(result, return_exceptions=True)
        await flow.aclose()


@pytest.mark.parametrize("failure", ["queued", "consumed", "overflow"])
async def test_terminal_primary_fault_revokes_ready_response_before_sdk_teardown(worker, failure):
    a = worker
    flow = a.events()
    emit(a, "StartOfTurn")
    assert await anext(flow) == ("start", "")
    a.floor.total, a.floor.quiet = 1200, 800
    emit(a, "EndOfTurn", QUESTION, 500)
    assert await asyncio.wait_for(anext(flow), 1) == ("end", QUESTION)
    (piece,) = [piece async for piece in a.reply(QUESTION)]
    pending = a.speak(piece)
    try:
        if failure == "overflow":
            for _ in range(a.input.inbox.maxsize + 1):
                emit(a, "Update")
        else:
            a.input.emit(ProviderFault("recognition disconnected"))
        if failure == "consumed":
            with pytest.raises(ProviderFault):
                await anext(flow)
        assert [block async for block in pending] == []
        a.playout.authorize.assert_not_called()
        a.playout.interrupt.assert_called_once()
        a.remember(piece, False, generation=piece.generation)
        assert a.history == [dict(role="user", content=QUESTION)]
        if failure != "consumed":
            with pytest.raises(ProviderFault):
                await anext(flow)
    finally:
        await flow.aclose()


async def broken_reader():
    yield SimpleNamespace(json=lambda: {"type": "Connected"})
    raise RuntimeError("unexpected transport failure")


async def test_primary_reader_exception_wakes_consumer_and_cuts_off_inflight_output(worker):
    a = worker
    a.select(QUESTION)
    a.confirm()
    (piece,) = [piece async for piece in a.reply(QUESTION)]
    phrase = a.speak(piece)
    audio = a.audio[ANSWER]
    assert audio.chunks.get_nowait() is MARKER
    assert audio.chunks.get_nowait() is None
    audio.chunks.put_nowait(MARKER)
    assert await anext(phrase) is MARKER
    tail = asyncio.create_task(anext(phrase, None))
    try:
        await asyncio.sleep(0)
        assert not tail.done()
        await a.input._read(broken_reader())
        audio.chunks.put_nowait(MARKER)
        assert await asyncio.wait_for(tail, 1) is None
        a.playout.interrupt.assert_called_once()
        with pytest.raises(ProviderFault):
            await asyncio.wait_for(a.input.receive(), 1)
    finally:
        tail.cancel()
        await asyncio.gather(tail, return_exceptions=True)
        await phrase.aclose()


async def test_secondary_reader_failure_keeps_primary_response(worker):
    a = worker
    a.select(QUESTION)
    a.confirm()
    (piece,) = [piece async for piece in a.reply(QUESTION)]
    a.input.preview_enabled = True
    await a.input._read(broken_reader(), secondary=True)
    assert not a.input.preview_enabled and not a.input.failed
    assert [block async for block in a.speak(piece)] == [MARKER]
    a.playout.interrupt.assert_not_called()


async def test_failed_pcm_send_never_leaves_pending_answer_live(worker):
    a = worker
    a.select(QUESTION)
    a.confirm()
    (piece,) = [p async for p in a.reply(QUESTION)]
    old = a.speak(piece)
    a.input.send.side_effect = ConnectionResetError("lost write")
    with pytest.raises(ConnectionResetError):
        await a.send(bytes(640))
    assert [p async for p in old] == []
    a.playout.interrupt.assert_called_once()
    a.playout.authorize.assert_not_called()
    assert a.input.failed
    with pytest.raises(ProviderFault):
        await asyncio.wait_for(a.input.receive(), 0.15)
    a.input.send.side_effect = None
    with pytest.raises(ProviderFault):
        await a.send(bytes(640))
    assert a.input.send.await_count == 1


async def test_unexpected_primary_failure_excludes_pending_revisions(worker):
    a = worker
    flow = a.events()
    try:
        emit(a, "StartOfTurn")
        emit(a, "EndOfTurn", QUESTION, 400)
        a.input.emit(ProviderFault("lost input"))
        with pytest.raises(ProviderFault):
            await asyncio.wait_for(anext(flow), 0.15)
        assert not a.history
        assert not a.selected and not a.final
        assert not a.active
        assert not a.tasks
        assert not a.input._hints
        assert a.input.inbox.empty()
        assert not await a.input.force(1)
        a.input.reconsider()
        with pytest.raises(ProviderFault):
            await asyncio.wait_for(a.input.receive(), 0.15)
    finally:
        await flow.aclose()


async def test_provider_read_fault_is_latched_even_after_idle_hints(worker):
    a = worker
    a.input.emit(dict(event="partial", sample=100, transcript="old draft"), "local")
    a.input.reconsider()
    a.input.emit(ProviderFault("failed turn"))
    with pytest.raises(ProviderFault):
        await a.input.receive()
    emit(a, "Update", QUESTION, 400)
    a.input.reconsider()
    with pytest.raises(ProviderFault):
        await asyncio.wait_for(a.input.receive(), 0.15)
    assert not a.input._hints
    assert a.input.failed and not await a.input.force(1)


async def test_force_failure_retires_pending_turn(worker):
    a = worker
    flow = a.events()
    emit(a, "StartOfTurn")
    assert await anext(flow) == ("start", "")
    pending = asyncio.create_task(anext(flow))
    try:
        a.floor.total, a.floor.quiet = 900, 400
        emit(a, "Update", QUESTION, 620)
        await processed(a, pending)
        a.input.primary.send_json.side_effect = TimeoutError("force")
        with pytest.raises(TimeoutError):
            await a.send(bytes(640))
        assert not a.active and not a.history and a.input.failed
        with pytest.raises(ProviderFault):
            await asyncio.wait_for(pending, 0.15)
        assert a.input.primary.send_json.await_count == 1
    finally:
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
        await flow.aclose()


async def test_broken_accompanying_recognition_message_revokes_current_phrase(worker):
    a = worker
    flow = a.events()
    a.select(QUESTION)
    a.confirm()
    (piece,) = [p async for p in a.reply(QUESTION)]
    stale = a.speak(piece)
    a.input.emit(dict(turn_index=1, event="Update", transcript=123))
    with pytest.raises((AttributeError, TypeError, ProviderFault)):
        await asyncio.wait_for(anext(flow), 0.15)
    assert [p async for p in stale] == []
    a.playout.interrupt.assert_called_once()
    a.playout.authorize.assert_not_called()


async def test_primary_reader_failure_during_inflight_command(worker):
    a = worker
    step = asyncio.Event()
    writing = asyncio.Event()

    async def write(_):
        writing.set()
        await step.wait()

    a.input.primary.send_json.side_effect = write
    call = asyncio.create_task(a.input.force(1))
    try:
        await asyncio.wait_for(writing.wait(), 0.15)
        a.input.emit(ProviderFault("primary fault while writing"))
        step.set()
        assert not await asyncio.wait_for(call, 0.15)
    finally:
        step.set()
        await asyncio.gather(call, return_exceptions=True)


async def test_normal_cancel_does_not_manufacture_a_provider_failure(worker):
    a = worker
    never = asyncio.Event()
    waiting = asyncio.Event()

    async def delayed(*args, **kwargs):
        waiting.set()
        await never.wait()

    a.input.send.side_effect = delayed
    send = asyncio.create_task(a.send(bytes(640)))
    await asyncio.wait_for(waiting.wait(), 1)
    send.cancel()
    with pytest.raises(asyncio.CancelledError):
        await send
    assert not a.input.failed and a.input.inbox.empty()


async def test_resumed_during_force_does_not_let_completed_write_restore_old_mark(worker):
    a = worker
    flow = a.events()
    blocked = asyncio.Event()
    release = asyncio.Event()

    async def write(_):
        blocked.set()
        await release.wait()

    a.input.primary.send_json.side_effect = write
    emit(a, "StartOfTurn")
    assert await anext(flow) == ("start", "")
    a.floor.total, a.floor.quiet = 920, 320
    emit(a, "Update", QUESTION, 700)
    event = asyncio.create_task(anext(flow))
    await processed(a, event)
    send = asyncio.create_task(a.send(bytes(640)))
    try:
        await asyncio.wait_for(blocked.wait(), 1)
        emit(a, "TurnResumed", REVISION, 780)
        await processed(a, event)
        release.set()
        await asyncio.wait_for(send, 1)
        assert not a.forced
        assert a.current_text == REVISION
        await a.send(bytes(640))
        assert a.input.primary.send_json.await_count == 1
        emit(a, "EndOfTurn", REVISION, 800)
        assert await asyncio.wait_for(event, 1) == ("end", REVISION)
    finally:
        release.set()
        event.cancel()
        await asyncio.gather(send, event, return_exceptions=True)
        await flow.aclose()


async def test_manual_end_cannot_claim_a_window_behind_an_already_known_restart(worker):
    a = worker
    flow = a.events()
    emit(a, "StartOfTurn")
    assert await anext(flow) == ("start", "")
    a.floor.total, a.floor.quiet, a.floor.last_restart = 1010, 310, 630
    emit(a, "Update", REVISION, 790)
    event = asyncio.create_task(anext(flow))
    try:
        await processed(a, event)
        await a.send(bytes(640))
        assert a.forced
        emit(a, "EndOfTurn", QUESTION, 470)
        await processed(a, event)
        await asyncio.sleep(0)
        assert a.floor.resumed
        assert not a.permission and not a.history
        assert not a.final
        a.input.emit(dict(event="StartOfTurn", turn_index=2))
        a.input.emit(
            dict(
                event="EndOfTurn",
                turn_index=2,
                transcript=REVISION,
                audio_window_end=(870 + a.input.offset_ms) / 1000,
            )
        )
        kind, words = await asyncio.wait_for(event, 1)
        assert kind == "end" and words.endswith(REVISION)
    finally:
        event.cancel()
        await asyncio.gather(event, return_exceptions=True)
        await flow.aclose()


async def test_other_text_reader_runtime_failure_notifies_consumer():
    from workers.voice_input import Transcription

    trace = SimpleNamespace(log=Mock())
    engine = Transcription(None, trace, None)
    engine.ws = broken_reader()
    engine.on_failure = Mock()
    await engine._read()
    with pytest.raises(ProviderFault):
        await asyncio.wait_for(engine.receive(), 0.3)
    assert engine.failed
    engine.on_failure.assert_called_once_with()


async def test_disappearing_local_primary_notifies_consumer():
    from workers.hybrid import HybridInput

    trace = SimpleNamespace(log=Mock())
    engine = HybridInput(None, trace, None)

    async def stopped():
        if False:
            yield

    engine.local = SimpleNamespace(events=stopped)
    engine.on_failure = Mock()
    await engine._read()
    with pytest.raises(ProviderFault):
        await asyncio.wait_for(engine.receive(), 0.3)
    assert engine.failed
    engine.on_failure.assert_called_once_with()


async def test_fault_inside_first_bulk_write_stops_later_mic_blocks(worker):
    a = worker

    async def write(*args, **kwargs):
        a.input.emit(ProviderFault("primary failed"))

    a.input.send.side_effect = write
    with pytest.raises(ProviderFault):
        await a.send(bytes(640 * 3))
    assert a.input.send.await_count == 1
    assert not a.active and not a.history


async def test_post_write_acoustic_veto_survives_a_later_reported_final_window(worker):
    a = worker
    flow = a.events()
    emit(a, "StartOfTurn")
    assert await anext(flow) == ("start", "")
    a.floor.total, a.floor.quiet, a.floor.last_restart = 1010, 310, 630
    emit(a, "Update", QUESTION, 790)
    event = asyncio.create_task(anext(flow))
    try:
        await processed(a, event)
        await a.send(bytes(640))
        assert a.forced
        block = b"\xac\x07\x54\xf8" * 160
        await a.send(block * 2)
        await a.send(bytes(640 * 20))
        assert a.floor.resumed
        emit(a, "EndOfTurn", QUESTION, 1450)
        await processed(a, event)
        assert a.floor.resumed and not a.history
        assert not a.final
    finally:
        event.cancel()
        await asyncio.gather(event, return_exceptions=True)
        await flow.aclose()
