"""The whole catalog is an operator setting and only reaches a fresh primary Flux stream."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import web

from control import app, rooms
from control.admission import RecordedMeter
from control.pool import CloudPool
from workers.adaptive import Adaptive
from workers.assisted import Assisted
from workers.vocabulary import VOCABULARY_STRATEGIES, read_vocabulary, vocabulary_terms
from workers.voice_input import Flux
from workers.voice_streams import ProviderFault

TERMS = ("Café Central", "Portico")
ACK = dict(type="ConfigureSuccess", keyterms=list(TERMS))


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(rooms, "LOCAL", tmp_path)
    for name in rooms.KEYS:
        monkeypatch.setenv(name, "fake-provider-token")
    monkeypatch.setattr(rooms, "check_voice_credit", AsyncMock(return_value=""))


def test_vocabulary_is_a_normalized_snapshot(tmp_path):
    file = tmp_path / "terms"
    file.write_bytes("\ufeff Cafe\u0301   Central \r\nPortico\r\n".encode())
    terms = read_vocabulary(file)
    file.write_bytes(b"Replaced")
    assert terms == TERMS
    assert len(vocabulary_terms([str(i) for i in range(100)])) == 100
    assert vocabulary_terms(["a" * 64]) == ("a" * 64,)


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"  ",
        b"hi\n\n",
        b"hello\n\nthere",
        b"hi\rthere",
        b"hi\t",
        b"hi\x00",
        b"hi\xff",
        "hi\u202e".encode(),
        "hi\u2028".encode(),
        "hi\u200b".encode(),
        "Cafe\u0301\nCAFÉ".encode(),
        b"word:2",
        b"one,two",
        b"a;b",
        b"KEY=private-marker",
        b"z" * 65,
        b"z" * 4097,
        b"\n".join(str(i).encode() for i in range(101)),
    ],
)
def test_bad_catalog_never_partially_loads_or_echoes_input(tmp_path, content):
    file = tmp_path / "private-marker"
    file.write_bytes(content)
    with pytest.raises(ValueError) as error:
        read_vocabulary(file)
    assert "private-marker" not in str(error.value)


@pytest.mark.parametrize("invalid", ["literal", [], [1], ["a\nb"], ["\ud800"], ["a", "A"]])
def test_worker_boundary_revalidates(invalid):
    with pytest.raises(ValueError):
        Flux(None, MagicMock(), None, vocabulary=invalid)


@pytest.mark.parametrize("strategy", VOCABULARY_STRATEGIES)
def test_cli_only_reads_an_explicit_file_once(monkeypatch, tmp_path, strategy):
    file = tmp_path / "terms"
    file.write_text("\n".join(TERMS))
    serve = AsyncMock()
    monkeypatch.setattr(app, "serve", serve)
    app.main(["--cloud", "--strategy", strategy, "--vocabulary-file", str(file)])
    assert serve.await_args.kwargs["vocabulary"] == TERMS
    app.main(["--cloud", "--strategy", strategy])
    assert serve.await_args.kwargs["vocabulary"] is None


@pytest.mark.parametrize(
    "mode",
    [
        [],
        ["--local"],
        ["--paid"],
        ["--cloud"],
        ["--cloud", "--strategy", "openai"],
        ["--cloud", "--strategy", "hybrid"],
    ],
)
def test_incompatible_cli_modes_reject_before_read(monkeypatch, mode):
    read = MagicMock()
    monkeypatch.setattr(app, "read_vocabulary", read)
    with pytest.raises(SystemExit, match="2"):
        app.main([*mode, "--vocabulary-file", "unused"])
    read.assert_not_called()


class Wire:
    """One connection. No network or reader races with the Configure exchange."""

    def __init__(self, reply=None, code=1000):
        self.reply, self.close_code = reply, code
        self.closed = False
        self.messages, self.frames = [], []
        self.configuring, self.stopped = asyncio.Event(), asyncio.Event()

    async def receive_json(self):
        if not self.messages:
            return {"type": "Connected"}
        self.configuring.set()
        if isinstance(self.reply, BaseException):
            raise self.reply
        if isinstance(self.reply, asyncio.Event):
            await self.reply.wait()
            return ACK
        return self.reply

    async def send_json(self, value):
        self.messages.append(value)

    async def send_bytes(self, pcm):
        self.frames.append(pcm)

    async def __aiter__(self):
        await self.stopped.wait()
        if False:
            yield None

    async def close(self):
        self.closed = True
        self.stopped.set()

    def exception(self):
        return None


@pytest.mark.asyncio
@pytest.mark.parametrize("terms", [None, TERMS])
async def test_exact_ack_precedes_padding_and_only_primary_sees_vocabulary(tmp_path, terms):
    trace, session = MagicMock(), AsyncMock()
    meter = RecordedMeter(tmp_path / "meter", trace)
    gate = asyncio.Event()
    primary, preview = Wire(gate), Wire()
    session.ws_connect.side_effect = [primary, preview]
    stream = Flux(session, trace, meter, vocabulary=terms)
    try:
        async with asyncio.timeout(2):
            start = asyncio.create_task(stream.start())
            if terms is not None:
                await primary.configuring.wait()
                assert not primary.frames and not stream.tasks and session.ws_connect.await_count == 1
                gate.set()
            await start
            await stream.send(bytes(640))
        assert primary.frames == [bytes(32 * stream.offset_ms), bytes(640)]
        assert primary.messages == ([{"type": "Configure", "keyterms": list(TERMS)}] if terms else [])
        assert not preview.messages
        main, spare = [call.kwargs["params"] for call in session.ws_connect.await_args_list]
        assert main.get("redact_usage") == ("true" if terms else None)
        assert "redact_usage" not in spare and "keyterm" not in main and "keyterm" not in spare
        assert meter.total() == {"deepgram": 40_000}
        configured = [c for c in trace.log.call_args_list if c.args[0] == "stt_vocabulary"]
        assert [c.kwargs["acknowledged"] for c in configured] == ([True] if terms else [])
        assert not any(term in str(trace.mock_calls) for term in (*TERMS, "fake-provider-token"))
    finally:
        await stream.close()
        meter.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        {"type": "ConfigureFailure", "description": "private-marker"},
        {"type": "ConfigureSuccess", "keyterms": list(reversed(TERMS))},
        {"type": "ConfigureSuccess", "keyterms": ["private-marker"]},
        {"type": "ConfigureSuccess"},
        {**ACK, "redact_usage": False},
        {"type": "Error", "error": "private-marker"},
        None,
        [],
        ValueError("private-marker"),
        ConnectionError("private-marker"),
        TimeoutError("private-marker"),
    ],
)
async def test_unconfirmed_setup_retains_one_charge_and_uncertain_cooldown(tmp_path, reply):
    session, trace = AsyncMock(), MagicMock()
    meter = RecordedMeter(tmp_path / "meter", trace)
    wire = Wire(reply, code=1006)
    session.ws_connect.return_value = wire
    stream = Flux(session, trace, meter, vocabulary=TERMS)
    try:
        with pytest.raises(ProviderFault) as error:
            await stream.start()
        await stream.close()
        assert wire.closed and not wire.frames and not stream.tasks
        assert session.ws_connect.await_count == 1
        assert meter.total() == {"deepgram": 20_000}
        assert meter.admission.snapshot("deepgram")["active"] == 1
        assert [c.kwargs["certain"] for c in trace.log.call_args_list if c.args[0] == "permit_end"] == [
            False
        ]
        assert [
            c.kwargs["acknowledged"] for c in trace.log.call_args_list if c.args[0] == "stt_vocabulary"
        ] == [False]
        for secret in (*TERMS, "private-marker", "fake-provider-token"):
            assert secret not in str(trace.mock_calls) + str(error.value)
    finally:
        meter.close()


@pytest.mark.asyncio
async def test_cancellation_during_configure_retires_only_the_registered_socket(tmp_path):
    session, trace = AsyncMock(), MagicMock()
    meter = RecordedMeter(tmp_path / "meter", trace)
    wire = Wire(asyncio.Event())
    session.ws_connect.return_value = wire
    stream = Flux(session, trace, meter, vocabulary=TERMS)
    try:
        async with asyncio.timeout(2):
            start = asyncio.create_task(stream.start())
            await wire.configuring.wait()
            start.cancel()
            with pytest.raises(asyncio.CancelledError):
                await start
        await stream.close()
        assert meter.total() == {"deepgram": 20_000}
        assert meter.admission.snapshot("deepgram")["active"] == 0
        assert wire.closed and not wire.frames and not stream.tasks
    finally:
        meter.close()


@pytest.mark.parametrize("strategy", ["openai", "overlap", "hybrid", "text", "final"])
def test_direct_construction_does_not_bypass_strategy_guard(strategy):
    with pytest.raises(ValueError, match="Vocabulary"):
        CloudPool(1, strategy=strategy, vocabulary=TERMS)
    with pytest.raises(ValueError, match="Vocabulary"):
        Adaptive(
            None, MagicMock(), dict(cloud_strategy=strategy, eagerness="high", vocabulary=TERMS), None
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("strategy", VOCABULARY_STRATEGIES)
async def test_no_caller_override_or_cross_room_state(strategy, monkeypatch, tmp_path):
    monkeypatch.setattr(rooms.Lab, "__aenter__", AsyncMock())
    monkeypatch.setattr(rooms.Worker, "boot", AsyncMock())
    monkeypatch.setattr(Assisted, "_prepare", AsyncMock())
    started = []

    async def boot_input(worker, spec):
        payload = json.loads(json.dumps(spec))  # real worker pipe serialization
        trace, client = MagicMock(), AsyncMock()
        primary, spare = Wire(ACK), Wire()
        client.ws_connect.side_effect = [primary, spare]
        meter = RecordedMeter(tmp_path / "meter", trace)
        agent = Adaptive(client, trace, payload, meter)
        try:
            await agent.input.start()
            assert payload["notes"] in agent.prompt
            assert not any(term in agent.prompt for term in TERMS)
            assert not spare.messages
            assert payload["notes"] not in str(client.ws_connect.await_args_list) + str(primary.messages)
            started.append((payload["room"], primary, "vocabulary" in payload))
        finally:
            await agent.input.close()
            await agent.speech.close()
            await agent.llm.close()
            meter.close()

    monkeypatch.setattr(rooms.Worker, "start", boot_input)
    settings = dict(condition="live", eagerness="medium", worker="livekit", clip="mic")
    for catalog in (list(TERMS), None):
        async with CloudPool(1, strategy=strategy, vocabulary=catalog) as pool:
            if catalog:
                catalog.clear()  # an external mutable input cannot rewrite the snapshot
            pool.slots[0].url = "ws://localhost"
            site = SimpleNamespace(app=web.Application())
            app.configure(site, pool)
            routes = {route.resource.canonical: route.handler for route in site.app.router.routes()}

            async def request(routes=routes, **kwargs):
                params = dict(**settings, **kwargs)
                return await routes["/api/start"](
                    SimpleNamespace(
                        headers={},
                        content_type="application/json",
                        content_length=200,
                        json=AsyncMock(return_value=params),
                    )
                )

            for key in ("vocabulary", "vocabulary_file", "keyterms"):
                with pytest.raises(web.HTTPBadRequest):
                    await request(**{key: "caller override"})
            status = (await routes["/api/status"](None)).text
            for note in ("first private note", "second private note"):
                reply = await request(notes=note)
                for term in TERMS:
                    assert term not in status + reply.text + str(pool.slots[0].active_info)
                await pool.stop(json.loads(reply.text)["room"])
    assert len({room for room, _, _ in started}) == len({socket for _, socket, _ in started}) == 4
    assert [included for _, _, included in started] == [True, True, False, False]
    message = dict(type="Configure", keyterms=list(TERMS))
    assert [socket.messages for _, socket, _ in started] == [[message], [message], [], []]
    usage = (tmp_path / "interactive.jsonl").read_text()
    assert not any(term in usage for term in (*TERMS, "private note", "fake-provider-token"))
