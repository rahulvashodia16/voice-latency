"""Two transports may compete, but only one can supply any answer audio."""

import asyncio
import base64
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import pytest_asyncio

from bench import paired
from control import app
from control.admission import RecordedMeter
from tests.test_voice_streams import Session
from workers import voice_recovery
from workers.adaptive import Adaptive
from workers.voice_streams import ProviderFault

FIRST = b"\xf0\x07" * 480
SECOND = b"\x10\x06" * 370
BACKUP = b"\x30\x09" * 2048
QUESTION = "When does rain usually fall?"
SPOKEN = "It varies by location."


class TestSession(Session):
    __test__ = False

    def __init__(self):
        super().__init__()
        self.posted = asyncio.Event()
        self.finished = asyncio.Event()
        self.blocks = asyncio.Queue()
        self.sends = 0
        self.status = 200
        self.content_type = "audio/pcm"

    @asynccontextmanager
    async def post(self, url, *, headers, json, params, allow_redirects, **kwargs):
        assert not allow_redirects and url.endswith("/stream")
        assert params == {"output_format": "pcm_24000"}
        assert json["text"] == SPOKEN + " " and json["apply_text_normalization"] == "on"
        assert headers == {"xi-api-key": "test"}
        self.sends += 1
        self.posted.set()

        async def chunks():
            while (payload := await self.blocks.get()) is not None:
                if isinstance(payload, Exception):
                    raise payload
                yield payload

        try:
            yield SimpleNamespace(
                status=self.status,
                content_type=self.content_type,
                content=SimpleNamespace(iter_any=chunks),
            )
        finally:
            self.finished.set()

    def supply(self, *blocks):
        for block in blocks:
            self.blocks.put_nowait(block)


@pytest_asyncio.fixture
async def worker(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test")
    monkeypatch.setattr(voice_recovery, "STALL_SECONDS", 0.08)
    trace = MagicMock()
    meter = RecordedMeter(tmp_path / "test.sqlite", trace)
    session = TestSession()
    agent = Adaptive(
        session,
        trace,
        dict(cloud_strategy="assisted", eagerness="high", experiment={"recover_speech": True}),
        meter,
    )
    await agent.speech.start()

    async def generate(*args, **kwargs):
        yield {"type": "response.output_text.delta", "delta": SPOKEN}
        yield {"type": "response.completed", "response": {}}

    agent.llm.request = generate
    try:
        yield agent, session
    finally:
        agent.clear()
        await asyncio.gather(*tuple(agent.tasks), return_exceptions=True)
        await agent.speech.close()
        meter.close()


async def begin(worker):
    agent, session = worker
    agent.select(QUESTION)
    agent.confirm()
    answer = await anext(agent.reply(QUESTION))
    await session.sockets[0].sent_count(4)
    return agent.speak(answer)


def websocket(session, *blocks, end=True):
    socket = session.sockets[0]
    for block in blocks:
        socket.put(dict(contextId="1", audio=base64.b64encode(block).decode()))
    if end:
        socket.put(dict(contextId="1", isFinal=True))


async def collect(stream):
    return b"".join([b async for b in stream])


def count(agent, event):
    return sum(c.args[0] == event for c in agent.trace.log.call_args_list)


async def attached(session):
    await asyncio.wait_for(session.posted.wait(), 2)


@pytest.mark.asyncio
async def test_http_wins_old_packets_never_reach_consumer_and_slots_drain(worker):
    agent, session = worker
    stream = await begin(worker)
    await attached(session)
    request = (len(SPOKEN) + 2) * 180
    assert agent.meter.total()["elevenlabs"] == request * 2
    session.supply(BACKUP[:1], BACKUP[1:1133], BACKUP[1133:], None)
    assert await collect(stream) == BACKUP
    assert count(agent, "speech_retry") == 1 and agent.delivered and agent.recovered
    assert session.sends == 1 and agent.final.voiced == 1
    assert agent.meter.admission.snapshot("elevenlabs")["active"] == 1
    websocket(session, FIRST, SECOND)
    async with asyncio.timeout(1):
        while agent.speech.channel.pending:
            await asyncio.sleep(0)
    assert agent.meter.admission.snapshot("elevenlabs")["active"] == 0
    assert not agent.audio and session.finished.is_set()
    assert agent.meter.total()["elevenlabs"] == request * 2


@pytest.mark.asyncio
async def test_socket_wins_after_reservation_no_output_from_loser(worker):
    agent, session = worker
    stream = await begin(worker)
    await attached(session)
    websocket(session, FIRST, SECOND)
    assert await collect(stream) == FIRST + SECOND
    await asyncio.wait_for(session.finished.wait(), 1)
    assert session.sends == 1 and agent.meter.admission.snapshot("elevenlabs")["active"] == 1
    assert count(agent, "speech_retry") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "condition",
    [
        "off",
        "interrupted",
        "other_retry",
        "unconfirmed",
        "pressure",
        "budget",
        "recent_activity",
        "other_opening",
        "stale",
        "already_delivered",
        "ended",
    ],
)
async def test_no_new_dispatch_without_authority_or_capacity(worker, condition):
    agent, session = worker
    if condition == "off":
        agent.recover_speech = False
    stream = await begin(worker)
    if condition == "interrupted":
        agent.floor.resumed = True
    if condition == "other_retry":
        agent.recovered = True
    if condition == "unconfirmed":
        agent.permission = False
    if condition == "pressure":
        for _ in range(2):
            agent.meter.admission.request("elevenlabs")
    if condition == "budget":
        agent.meter.reserve("elevenlabs", 50_000_000 - agent.meter.total()["elevenlabs"] - 1, "other")
    if condition == "recent_activity":
        await asyncio.sleep(0.055)
        session.sockets[0].put(dict(contextId="other", audio=""))
    if condition == "other_opening":
        agent.final.opening = "Another sentence."
    if condition == "stale":
        agent.selected_at -= 3
    if condition == "already_delivered":
        agent.delivered = True
    if condition == "ended":
        agent.trace.ended = True
    await asyncio.sleep(0.12)
    assert not session.sends and not count(agent, "speech_retry")
    websocket(session, FIRST)
    assert await collect(stream) == FIRST


@pytest.mark.asyncio
async def test_private_unselected_never_dispatches(worker):
    agent, session = worker
    agent.propose(QUESTION, "primary", eager=True)
    await session.sockets[0].sent_count(4)
    await asyncio.sleep(0.14)
    assert not session.sends and not agent.recovered
    websocket(session, FIRST)


@pytest.mark.asyncio
async def test_first_socket_block_prevents_any_later_restart(worker):
    agent, session = worker
    stream = await begin(worker)
    websocket(session, FIRST, end=False)
    assert await anext(stream) == FIRST
    await asyncio.sleep(0.14)
    assert session.sends == 0
    websocket(session, SECOND)
    assert await collect(stream) == SECOND
    assert not agent.recovered


@pytest.mark.asyncio
async def test_clear_cancels_both_and_no_replacement_leaks(worker):
    agent, session = worker
    stream = await begin(worker)
    pending = asyncio.create_task(collect(stream))
    await attached(session)
    agent.clear()
    websocket(session, FIRST)
    session.supply(BACKUP, None)
    assert await pending == b""
    await asyncio.wait_for(session.finished.wait(), 1)
    assert not agent.delivered and count(agent, "speech_retry") == 1
    assert not agent.history or all(e["role"] == "user" for e in agent.history)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["malformed", "status", "bad_media", "empty", "network"])
async def test_bad_backup_keeps_original_response_available(worker, failure):
    _, session = worker
    if failure == "status":
        session.status = 429
    if failure == "bad_media":
        session.content_type = "audio/mpeg"
    stream = await begin(worker)
    await attached(session)
    if failure == "malformed":
        session.supply(b"x")
    if failure == "network":
        session.supply(OSError())
    session.supply(None)
    await asyncio.wait_for(session.finished.wait(), 1)
    websocket(session, FIRST)
    assert await collect(stream) == FIRST
    assert session.sends == 1


@pytest.mark.asyncio
async def test_never_splice_after_first_backup_packet(worker):
    _, session = worker
    stream = await begin(worker)
    await attached(session)
    session.supply(BACKUP)
    assert (await anext(stream)) in BACKUP
    websocket(session, FIRST)
    session.supply(OSError())
    with pytest.raises(ProviderFault):
        await collect(stream)
    assert session.sends == 1


def test_explicit_switch_and_no_other_change():
    args = paired.parser().parse_args(["input", "folder", "--arms", "combined", "rescue"])
    a, b = [vars(paired.config(args, arm)) for arm in args.arms]
    assert {k for k in a if a[k] != b[k]} == {"out", "recover_speech"}
    assert b["recover_speech"] and not a["recover_speech"]
    with pytest.raises(SystemExit):
        app.main(["--cloud", "--strategy", "local-voice", "--recover-speech"])
    with patch.object(app, "serve") as start:
        app.main(["--cloud", "--strategy", "assisted", "--recover-speech"])
        assert start.await_args.kwargs["recover_speech"] is True
    with pytest.raises(ValueError, match="recovery"):
        Adaptive(
            None,
            MagicMock(),
            dict(cloud_strategy="hybrid", eagerness="high", experiment={"recover_speech": True}),
            None,
        )


@pytest.mark.asyncio
async def test_two_real_transports_with_delayed_socket_and_split_samples(worker, monkeypatch):
    from aiohttp import ClientSession, web
    from aiohttp.test_utils import TestServer

    c, _ = worker
    await c.speech.close()
    entered, late, drained = asyncio.Event(), asyncio.Event(), asyncio.Event()
    attempts = []

    async def stall(request):
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        messages = [await socket.receive_json() for _ in range(4)]
        attempts.append(messages[1]["text"])
        entered.set()
        await late.wait()
        label = messages[0]["context_id"]
        await socket.send_json(dict(context_id=label, audio=base64.b64encode(FIRST).decode()))
        await socket.send_json(dict(context_id=label, is_final=True))
        drained.set()
        await socket.receive()
        return socket

    async def standby(request):
        info = await request.json()
        assert entered.is_set()
        assert request.query["output_format"] == "pcm_24000"
        assert request.headers["xi-api-key"] == "test"
        attempts.append(info["text"])
        response = web.StreamResponse(headers={"Content-Type": "audio/pcm"})
        await response.prepare(request)
        for x in (BACKUP[:1], BACKUP[1:49], BACKUP[49:]):
            await response.write(x)
            await asyncio.sleep(0)
        await response.write_eof()
        return response

    app = web.Application()
    app.router.add_get("/socket", stall)
    app.router.add_post("/once", standby)
    async with TestServer(app) as server, ClientSession() as session:

        class Local:
            ws_connect = session.ws_connect

            def post(self, url, **kwargs):
                assert url.startswith("https://api.elevenlabs.io/v1/text-to-speech/")
                return session.post(server.make_url("/once"), **kwargs)

        from workers.voice_output import Flash

        c.speech = Flash(Local(), c.trace, c.meter)
        c.speech.channel.admission = c.meter.admission
        c.speech.channel.url = server.make_url("/socket").with_scheme("ws")
        monkeypatch.setattr(voice_recovery, "STALL_SECONDS", 0.25)
        try:
            async with asyncio.timeout(5):
                await c.speech.start()
                c.select(QUESTION)
                c.confirm()
                answer = await anext(c.reply(QUESTION))
                assert await collect(c.speak(answer)) == BACKUP
                assert not await collect(c.speak(answer))
                assert c.speech.channel.pending
                late.set()
                await drained.wait()
                while c.speech.channel.pending:
                    await asyncio.sleep(0)
                assert attempts == [SPOKEN + " "] * 2
                assert count(c, "speech_retry") == 1 and count(c, "speech_recovered") == 1
                assert c.meter.admission.snapshot("elevenlabs")["active"] == 0
        finally:
            late.set()
            await c.speech.close()


@pytest.mark.asyncio
async def test_new_voice_invalidates_standby_during_first_read(worker):
    agent, session = worker
    stream = await begin(worker)
    await attached(session)
    agent.floor.resumed = True
    session.supply(BACKUP, None)
    await asyncio.wait_for(session.finished.wait(), 1)
    assert not agent.delivered and not count(agent, "speech_recovered")
    agent.clear()
    websocket(session, FIRST)
    assert await collect(stream) == b""


@pytest.mark.asyncio
async def test_no_switch_if_socket_already_delivered_silence(worker):
    agent, session = worker
    stream = await begin(worker)
    websocket(session, bytes(640), end=False)
    await asyncio.sleep(0.13)
    websocket(session, SECOND)
    assert await collect(stream) == SECOND
    assert session.sends == 0 and not agent.recovered


@pytest.mark.asyncio
async def test_http_silence_and_odd_early_bytes_keep_the_socket_in_play(worker):
    agent, session = worker
    stream = await begin(worker)
    await attached(session)
    session.supply(bytes(5001))
    await asyncio.sleep(0.01)
    websocket(session, SECOND)
    assert await collect(stream) == SECOND
    assert count(agent, "speech_retry") == 1 and not count(agent, "speech_recovered")


@pytest.mark.asyncio
async def test_socket_disconnect_after_recovery_dispatch_keeps_one_answer(worker):
    agent, session = worker
    stream = await begin(worker)
    await attached(session)
    session.sockets[0].put(None)
    session.supply(BACKUP, None)
    assert await collect(stream) == BACKUP
    assert count(agent, "speech_retry") == 1 and count(agent, "speech_recovered") == 1
    assert len(session.sockets) == 1 and session.sends == 1


@pytest.mark.asyncio
async def test_controlled_driver_uses_no_text_or_recognition_service(tmp_path, monkeypatch):
    import wave

    import aiohttp
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    from bench.voice_recovery import schedule, trial
    from workers import cloud

    monkeypatch.setattr(voice_recovery, "STALL_SECONDS", 0.15)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(cloud, "LEDGER", tmp_path / "trial.sqlite")
    attempts = []

    async def ws_handler(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        inputs = [await ws.receive_json() for _ in range(4)]
        attempts.append(inputs[1]["text"])
        label = inputs[0]["context_id"]
        await ws.send_json(dict(context_id=label, audio=base64.b64encode(FIRST).decode()))
        await ws.send_json(dict(context_id=label, is_final=True))
        await ws.receive()
        return ws

    async def http_handler(request):
        attempts.append((await request.json())["text"])
        return web.Response(body=BACKUP, content_type="audio/pcm")

    app = web.Application()
    app.router.add_get("/socket", ws_handler)
    app.router.add_post("/once", http_handler)
    async with TestServer(app) as server, aiohttp.ClientSession() as session:

        class Local:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def ws_connect(self, url, **kwargs):
                assert url.startswith("wss://api.elevenlabs.io/")
                return await session.ws_connect(server.make_url("/socket").with_scheme("ws"), **kwargs)

            def post(self, url, **kwargs):
                assert url.startswith("https://api.elevenlabs.io/")
                return session.post(server.make_url("/once"), **kwargs)

        monkeypatch.setattr(aiohttp, "ClientSession", Local)
        assert len(schedule()) == 6
        for i, offer in enumerate(schedule()[:3]):
            path = tmp_path / f"{i}.wav"
            if offer["delay_ms"]:
                offer["delay_ms"] = 600
            output = await trial(offer, path)
            assert output["released"] == 1 and output["requests"] == 1 + (i == 2)
            assert output["used_http"] == (i == 2)
            with wave.open(str(path)) as f:
                assert f.readframes(f.getnframes()) == (BACKUP if i == 2 else FIRST)
        assert len(attempts) == 4 and len(set(attempts)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("condition", ["private", "confirmed"])
async def test_clear_before_packet_task_does_not_charge(worker, condition):
    from workers.adaptive import Draft

    agent, session = worker
    d = Draft(QUESTION, QUESTION, opening=SPOKEN)
    if condition == "confirmed":
        agent.selected = agent.final = d
        agent.permission = True
        d.confirmed.set()
    agent.render(SPOKEN, d)
    await asyncio.sleep(0)
    assert len(session.sockets[0].sent) == 0
    agent.clear()
    await asyncio.gather(*tuple(agent.tasks), return_exceptions=True)
    assert not session.sockets[0].sent and not agent.meter.total()


@pytest.mark.asyncio
async def test_delayed_selection_rechecks_already_silent_voice(worker):
    agent, session = worker
    agent.propose(QUESTION, "primary", eager=True)
    await session.sockets[0].sent_count(4)
    await asyncio.sleep(0.15)
    assert not session.sends
    stream = await begin(worker)
    await attached(session)
    session.supply(BACKUP, None)
    assert await collect(stream) == BACKUP
    websocket(session, FIRST)


@pytest.mark.asyncio
async def test_late_socket_write_starts_clock_at_submission(worker):
    agent, session = worker
    channel = agent.speech.channel
    async with channel.lock:
        opening = asyncio.create_task(begin(worker))
        await asyncio.sleep(0.16)
        assert not session.sends
    stream = await opening
    await attached(session)
    session.supply(BACKUP, None)
    assert await collect(stream) == BACKUP
    websocket(session, FIRST)


@pytest.mark.asyncio
async def test_two_ready_discard_malformed_first_candidate(worker):
    agent, session = worker
    stream = await begin(worker)
    await attached(session)
    websocket(session, b"x")
    session.supply(BACKUP, None)
    assert await collect(stream) == BACKUP
    assert count(agent, "speech_retry") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("cause", ["ended", "resumed"])
async def test_recheck_after_buffering_backup_before_output(worker, cause):
    agent, session = worker
    stream = await begin(worker)
    await attached(session)
    session.supply(BACKUP, None)
    await asyncio.wait_for(session.finished.wait(), 1)
    if cause == "ended":
        agent.trace.ended = True
    else:
        agent.floor.resumed = True
    assert not await collect(stream)
    assert not agent.delivered and not agent.final.voiced
    websocket(session, FIRST)


@pytest.mark.asyncio
async def test_expired_abandoned_lane_must_not_terminate_an_active_phrase(worker):
    agent, session = worker
    stream = await begin(worker)
    await attached(session)
    session.supply(BACKUP, None)
    assert await collect(stream) == BACKUP
    channel = agent.speech.channel
    old = channel.pending["1"]
    assert old.abandoned
    followup = asyncio.create_task(collect(agent.speech.chunks("Continue.")))
    await session.sockets[0].sent_count(8)
    channel._expire("1", old)
    assert "2" in channel.pending and not old.permit.closed
    session.sockets[0].put(dict(contextId="2", audio=base64.b64encode(FIRST).decode()))
    session.sockets[0].put(dict(contextId="2", isFinal=True))
    assert await followup == FIRST
    channel._expire("1", old)
    assert old.permit.closed and not channel.pending


@pytest.mark.asyncio
async def test_wrong_draft_does_not_send_while_another_request_selected(worker):
    from workers.adaptive import Draft

    agent, session = worker
    agent.render(SPOKEN, Draft("a", "a", opening=SPOKEN))
    await asyncio.sleep(0)
    agent.selected = Draft("b", "b", opening="That's different.")
    for _ in range(6):
        await asyncio.sleep(0)
    assert not agent.meter.total() and not session.sockets[0].sent
    assert SPOKEN not in agent.audio


@pytest.mark.asyncio
async def test_one_sample_is_not_an_http_answer(worker):
    _, session = worker
    stream = await begin(worker)
    await attached(session)
    session.supply(BACKUP[:2], None)
    await asyncio.wait_for(session.finished.wait(), 1)
    websocket(session, FIRST)
    assert await collect(stream) == FIRST


@pytest.mark.asyncio
async def test_idle_lane_not_masked_by_later_writer_lock(worker):
    agent, session = worker
    stream = await begin(worker)
    async with agent.speech.channel.lock:
        await attached(session)
        session.supply(BACKUP, None)
        assert await collect(stream) == BACKUP
    websocket(session, FIRST)


@pytest.mark.asyncio
async def test_slow_or_failed_loser_cleanup_cannot_withhold_first_packet(worker, monkeypatch):
    agent, session = worker
    original = session.post
    slow, finish = asyncio.Event(), asyncio.Event()

    @asynccontextmanager
    async def delayed(*args, **kwargs):
        try:
            async with original(*args, **kwargs) as r:
                yield r
        finally:
            slow.set()
            await finish.wait()
            raise OSError("closing response")

    monkeypatch.setattr(session, "post", delayed)
    stream = await begin(worker)
    await attached(session)
    websocket(session, FIRST, end=False)
    try:
        assert await asyncio.wait_for(anext(stream), 1) == FIRST
        await asyncio.wait_for(slow.wait(), 1)
    finally:
        finish.set()
    websocket(session, SECOND)
    assert await collect(stream) == SECOND


@pytest.mark.asyncio
async def test_failed_lease_renewal_fails_closed_without_unhandled_timer(worker):
    import sqlite3

    agent, session = worker
    stream = await begin(worker)
    await attached(session)
    session.supply(BACKUP, None)
    assert await collect(stream) == BACKUP
    channel = agent.speech.channel
    old = channel.pending["1"]
    assert old.abandoned
    followup = asyncio.create_task(collect(agent.speech.chunks("Continue.")))
    await session.sockets[0].sent_count(8)
    before = agent.meter.total()
    try:
        with patch.object(old.permit.pool, "renew", side_effect=sqlite3.OperationalError("locked")):
            channel._expire("1", old)
        with pytest.raises(ProviderFault, match="lease") as fault:
            await asyncio.wait_for(followup, 1)
        assert not fault.value.retryable
        assert not channel.pending and old.permit.closed
        assert agent.meter.total() == before and session.sends == 1
    finally:
        followup.cancel()
        await asyncio.gather(followup, return_exceptions=True)

