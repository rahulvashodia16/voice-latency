"""Exercise the complete packet path through the actual lane, draft and player."""

import asyncio
import base64
from unittest.mock import MagicMock, patch

import pytest

from bench import paired
from bench.text_transfer import CONCISE
from control import app
from tests.test_voice_recovery import FIRST, SECOND, SPOKEN, begin, collect, count, websocket
from tests.test_voice_recovery import worker as worker
from workers.adaptive import Adaptive, Audio
from workers.answer import DISPUTE_RULE, instructions
from workers.clarification import response_instructions
from workers.phrase_delivery import MAX_PHRASE, PhraseAudio
from workers.voice_streams import ProviderFault


@pytest.mark.parametrize("arm,flag", [("values", "direct_values"), ("buffered", "complete_voice")])
def test_delivery_switches_have_only_one_effect(arm, flag, monkeypatch):
    args = paired.parser().parse_args(
        ["demo", "foo", "--strategy", "assisted", "--arms", arm, "combined"]
    )
    original = vars(paired.config(args, "combined"))
    other = vars(paired.config(args, arm))
    assert {k for k in original if original[k] != other[k]} == {"out", flag}
    assert not original[flag] and other[flag]
    option = "--" + flag.replace("_", "-")
    with pytest.raises(SystemExit):
        app.main(["--cloud", option])
    with patch.object(app, "serve") as serve:
        app.main(["--cloud", "--strategy", "assisted", option])
        assert serve.await_args.kwargs[flag] is True
    monkeypatch.setenv("ELEVENLABS_API_KEY", "dummy")
    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    spec = dict(cloud_strategy="assisted", eagerness="high", notes="Hello.")
    default = Adaptive(None, MagicMock(), spec, None)
    subject = Adaptive(None, MagicMock(), dict(spec, experiment={flag: True}), None)
    assert default.prompt == instructions(spec["notes"])
    assert (default.prompt != subject.prompt) == (flag == "direct_values")
    assert default.threshold == subject.threshold and default.max_drafts == subject.max_drafts
    assert subject.complete_voice == (flag == "complete_voice")
    for invalid in ("false", 1, None):
        with pytest.raises(ValueError):
            Adaptive(None, MagicMock(), dict(spec, experiment={flag: invalid}), None)
    for strategy in ("openai", "overlap", "hybrid"):
        with pytest.raises(ValueError):
            Adaptive(
                None, MagicMock(), dict(spec, cloud_strategy=strategy, experiment={flag: True}), None
            )


def test_prompt_is_the_frozen_candidate_and_does_not_replace_dispute_rules():
    for disputed in (True, False):
        prompt = response_instructions("Hi", clarify=False, direct_values=True, disputed=disputed)
        assert prompt == CONCISE + (DISPUTE_RULE if disputed else "") + "\nCall notes:\nHi"


def test_buffer_capacity_and_time_telemetry():
    trace = MagicMock()
    with patch("workers.phrase_delivery.time.monotonic", side_effect=[0, 0.12, 0.27, 0.30, 0.59]):
        watch = PhraseAudio(trace, complete=True, epoch=11, attempt=0)
        watch.receive(bytes(4800))
        watch.receive(bytes(2400))
        watch.receive(bytes(480))
        assert watch.finish() == bytes(7680)
        watch.report()
    with pytest.raises(ProviderFault):
        watch.finish()
    with pytest.raises(ProviderFault):
        watch.receive(FIRST)
    fields = trace.log.call_args.kwargs
    assert fields["blocks"] == 3 and fields["pcm_ms"] == 160
    assert fields["continuous_deficit_ms"] == 50 and fields["max_gap_ms"] == 150
    assert fields["elapsed_ms"] == 590 and fields["last_ms"] == 300
    assert "text" not in fields and "audio" not in fields
    watch = PhraseAudio(trace, complete=True, epoch=12, attempt=0)
    watch.receive(bytes(MAX_PHRASE - 2))
    with pytest.raises(ProviderFault):
        watch.receive(bytes(4))


async def queued(agent, key):
    async with asyncio.timeout(1):
        while not getattr(agent.audio[SPOKEN], key):
            await asyncio.sleep(0)


@pytest.mark.asyncio
@pytest.mark.parametrize("buffered", [True, False])
async def test_keep_full_pcm_until_successful_terminal(worker, buffered):
    agent, session = worker
    agent.complete_voice = buffered
    output = await begin(worker)
    first = asyncio.create_task(anext(output))
    websocket(session, FIRST, end=False)
    await queued(agent, "received_partial" if buffered else "ready")
    if buffered:
        assert not first.done() and not agent.delivered
        assert not agent.audio[SPOKEN].ready and not count(agent, "prepared_pcm")
    else:
        assert await first == FIRST and agent.delivered
    session.sockets[0].put(dict(context_id="1", is_final=True, audio=base64.b64encode(SECOND).decode()))
    assert await first + await collect(output) == FIRST + SECOND
    assert agent.final.voiced == 1 and count(agent, "prepared_pcm") == 1
    assert count(agent, "phrase_delivery") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["disconnect", "provider", "bad", "odd", "conflict"])
async def test_partial_fault_never_leaks_or_retries(worker, fault):
    agent, session = worker
    agent.complete_voice = True
    output = await begin(worker)
    websocket(session, FIRST, end=False)
    await queued(agent, "received_partial")
    if fault == "odd":
        websocket(session, b"x")
    else:
        item = {
            "disconnect": None,
            "provider": dict(contextId="1", error="server_error"),
            "bad": dict(contextId="1", isFinal="false"),
            "conflict": dict(contextId="1", isFinal=True, is_final=False),
        }[fault]
        session.sockets[0].put(item)
    seen = []
    with pytest.raises(ProviderFault):
        async for packet in output:
            seen.append(packet)
    assert not seen and not agent.delivered and not agent.final.voiced
    assert not count(agent, "prepared_pcm") and not count(agent, "speech_retry")
    assert count(agent, "synthesis_input") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("cause", ["epoch", "resumed", "shutdown", "permission", "buffer"])
async def test_new_information_closes_the_old_delivery(worker, cause):
    agent, session = worker
    agent.complete_voice = True
    output = await begin(worker)
    pending = asyncio.create_task(collect(output))
    websocket(session, FIRST, end=False)
    await queued(agent, "received_partial")
    if cause == "epoch":
        agent.clear()
    elif cause == "resumed":
        agent.floor.resumed = True
    elif cause == "shutdown":
        agent.trace.ended = True
    elif cause == "permission":
        agent.permission = False
    elif cause == "buffer":
        agent.audio[SPOKEN] = Audio()
    websocket(session, SECOND)
    assert await asyncio.wait_for(pending, 1) == b""
    assert not agent.delivered
    if cause == "buffer":
        assert SPOKEN in agent.audio


@pytest.mark.asyncio
async def test_silent_first_pcm_does_not_create_a_voice(worker):
    agent, session = worker
    agent.complete_voice = True
    output = await begin(worker)
    websocket(session, bytes(2400))
    with pytest.raises(ProviderFault):
        await collect(output)
    assert not agent.delivered and not count(agent, "prepared_pcm")
    assert not agent.final.voiced


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        {"contextId": "1", "context_id": "2", "isFinal": True, "audio": "AQIDBA=="},
        {"audio": "AAAAAA=="},
        {"contextId": "bad", "audio": "AAAAAA=="},
        {"contextId": "1", "audio": []},
        {"contextId": "1", "isFinal": True, "error": {}},
        {"contextId": "1", "audio": "AQIDBA==", "error": "server_error"},
        {"contextId": "1", "is_final": "false"},
        {"contextId": "1", "is_final": 0},
        {"contextId": "1", "isFinal": None, "is_final": True},
    ],
)
async def test_bad_packet_invalidates_a_buffered_prefix(worker, bad):
    agent, session = worker
    agent.complete_voice = True
    stream = await begin(worker)
    websocket(session, FIRST, end=False)
    await queued(agent, "received_partial")
    session.sockets[0].put(bad)
    websocket(session, SECOND)
    with pytest.raises(ProviderFault):
        await asyncio.wait_for(collect(stream), 1)
    assert not agent.delivered and not count(agent, "speech_retry")


@pytest.mark.asyncio
async def test_only_one_sample_at_the_end_cannot_count_as_a_phrase(worker):
    agent, session = worker
    agent.complete_voice = True
    stream = await begin(worker)
    websocket(session, bytes(4800) + FIRST[:2])
    with pytest.raises(ProviderFault):
        await collect(stream)
    assert not agent.delivered and not agent.final.voiced


@pytest.mark.asyncio
async def test_valid_active_audio_ignores_unrelated_terminal(worker):
    agent, session = worker
    agent.complete_voice = True
    stream = await begin(worker)
    session.sockets[0].put(dict(contextId="retired", isFinal="false"))
    websocket(session, FIRST)
    assert await collect(stream) == FIRST


@pytest.mark.asyncio
@pytest.mark.parametrize("recover", [False, True])
@pytest.mark.parametrize("case", ["write", "simultaneous"])
async def test_no_retry_with_pcm_observed_before_consumer(worker, recover, case):
    from tests.test_voice_recovery import QUESTION

    agent, session = worker
    socket = session.sockets[0]
    send = socket.send_json
    agent.complete_voice = True
    agent.recover_speech = recover

    async def deliver(message):
        await send(message)
        if message.get("close_context"):
            if case == "simultaneous":
                socket.put(
                    dict(contextId="1", audio=base64.b64encode(FIRST).decode(), error="server_error")
                )
            else:
                websocket(session, FIRST, end=False)
                async with asyncio.timeout(1):
                    while agent.speech.channel.pending["1"].inbox.empty():
                        await asyncio.sleep(0)
                raise ConnectionResetError()

    socket.send_json = deliver
    agent.select(QUESTION)
    agent.confirm()
    request = await anext(agent.reply(QUESTION))
    with pytest.raises(ProviderFault):
        await asyncio.wait_for(collect(agent.speak(request)), 1)
    assert not agent.recovered and not agent.delivered and len(session.sockets) == 1
    assert count(agent, "synthesis_input") == 1


@pytest.mark.asyncio
async def test_default_socket_rechecks_ownership_at_dispatch(worker):
    from workers.adaptive import Draft

    agent, session = worker
    agent.recover_speech = False
    old = Draft("initial", "initial", opening=SPOKEN)
    async with agent.speech.channel.lock:
        pending = agent.render(SPOKEN, old)
        await asyncio.sleep(0)
        agent.selected = Draft("changed", "changed", opening="A different opening.")
    await asyncio.gather(pending.writer, return_exceptions=True)
    assert not session.sockets[0].sent and not count(agent, "synthesis_input")
    assert SPOKEN not in agent.audio


@pytest.mark.asyncio
async def test_clean_buffered_winner_does_not_wait_for_other_transport_cleanup(worker, monkeypatch):
    from contextlib import asynccontextmanager

    from tests.test_voice_recovery import attached

    agent, session = worker
    agent.complete_voice = True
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

    monkeypatch.setattr(session, "post", delayed)
    stream = await begin(worker)
    await attached(session)
    websocket(session, FIRST, SECOND)
    try:
        await asyncio.wait_for(slow.wait(), 1)
        assert await asyncio.wait_for(collect(stream), 1) == FIRST + SECOND
        assert agent.speech.channel.retiring
        closing = asyncio.create_task(agent.speech.close())
        await asyncio.sleep(0)
        assert not closing.done()
    finally:
        finish.set()
    await asyncio.wait_for(closing, 1)
    assert not agent.speech.channel.retiring


@pytest.mark.asyncio
@pytest.mark.parametrize("flag", ["isFinal", "is_final"])
@pytest.mark.parametrize("buffered", [False, True])
async def test_flash_null_marker_carries_audio_but_cannot_complete(worker, flag, buffered):
    agent, session = worker
    agent.complete_voice = buffered
    stream = await begin(worker)
    reader = asyncio.create_task(collect(stream))
    sock = session.sockets[0]
    sock.put(dict(contextId="1", audio=base64.b64encode(FIRST).decode(), **{flag: None}))
    async with asyncio.timeout(1):
        while not reader.done() and (SPOKEN not in agent.audio or not (
            agent.audio[SPOKEN].received_partial if buffered else agent.delivered
        )):
            await asyncio.sleep(0)
    if reader.done():
        pytest.fail(f"Null flag ended or rejected the stream: {reader.exception()}")
    assert agent.delivered == (not buffered) and "1" in agent.speech.channel.pending
    sock.put(dict(contextId="1", audio=None, **{flag: True}))
    assert await asyncio.wait_for(reader, 1) == FIRST
    assert agent.final.voiced == 1 and count(agent, "synthesis_input") == 1
