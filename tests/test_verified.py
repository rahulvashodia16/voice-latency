"""A loss is reported by the worker. A quote is never itself authority."""

import asyncio
import base64
import json
from unittest.mock import MagicMock, patch

import pytest
import pytest_asyncio

from bench import paired
from control import app
from control.admission import RecordedMeter
from tests.test_voice_streams import Session
from workers import evidence
from workers.adaptive import Adaptive
from workers.history_gap import GAP
from workers.packet_window import PacketWindow
from workers.tiers import DEFAULT, PROFILES
from workers.voice_streams import ProviderFault

CURRENT = "Which room is booked?"
ASK = "Which room did you choose?"
PLAN = {"parts": [dict(request="room", kind="ask", spoken=ASK, evidence=[])]}
RAW = json.dumps(PLAN)
PCM = b"\x35\x12" * 480


def setup(monkeypatch, meter, **experiment):
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "unused")
    trace = MagicMock()
    trace.ended = False
    agent = Adaptive(
        Session(),
        trace,
        dict(cloud_strategy="assisted", eagerness="high", notes="Two spaces.", experiment=experiment),
        meter,
    )
    return agent


def test_options_and_default(monkeypatch):
    a = setup(monkeypatch, None)
    assert not a.verify_missed
    for value in (True, "false", 1, None):
        with pytest.raises(ValueError):
            setup(monkeypatch, None, verify_missed=value)
    for strategy in ["assisted", "adaptive"]:
        command = ["--cloud", "--strategy", strategy, "--verify-missed"]
        with pytest.raises(SystemExit):
            app.main(command)
        with patch.object(app, "serve") as serve:
            app.main([*command, "--clarify-missed"])
            assert serve.await_args.kwargs["verify_missed"]
    with pytest.raises(SystemExit):
        app.main(["--cloud", "--strategy", "local-voice", "--verify-missed", "--clarify-missed"])
    flags = paired.parser().parse_args(["file", "folder", "--arms", "ask", "verified"])
    check, ask = (vars(paired.config(flags, name)) for name in ("verified", "ask"))
    assert ask["clarify_missed"] and check["verify_missed"]
    assert {k for k in check if check[k] != ask[k]} == {"out", "verify_missed"}


@pytest_asyncio.fixture
async def call(tmp_path, monkeypatch):
    meter = RecordedMeter(tmp_path / "cost.sqlite", MagicMock())
    a = setup(monkeypatch, meter, clarify_missed=True, verify_missed=True)
    await a.llm.connect()
    await a.speech.start()
    try:
        yield a, a.llm.ws, a.speech.channel.ws
    finally:
        a.clear()
        await asyncio.gather(*tuple(a.tasks), return_exceptions=True)
        await a.llm.close()
        await a.speech.close()
        meter.close()


def gap(a):
    a._append_history("user", "West")
    a._append_history("assistant", "West it is.")
    a._mark_gap()


def delta(ws, value):
    ws.put(dict(type="response.output_text.delta", delta=value, stream_id=ws.sent[-1]["stream_id"]))


def end(ws, kind="response.completed", status="completed", model=None):
    sent = ws.sent[-1]
    ws.put(
        dict(
            type=kind,
            stream_id=sent["stream_id"],
            response=dict(
                status=status,
                model=model or sent["model"],
                usage=dict(input_tokens=93, output_tokens=33),
            ),
        )
    )


def finish_voice(ws):
    ws.put(dict(contextId="1", isFinal=None, audio=base64.b64encode(PCM).decode()))
    ws.put(dict(contextId="1", isFinal=True, audio=None))


async def wait_for_delta(a):
    async with asyncio.timeout(1):
        while not a.selected.has_token:
            await asyncio.sleep(0)


@pytest.mark.asyncio
@pytest.mark.parametrize("evicted", [False, True])
async def test_ordinary_response_before_gap_or_after_eviction(call, evicted):
    a, chat, _ = call
    if evicted:
        gap(a)
        for i in range(25):
            a._append_history("user", str(i))
    a.propose(CURRENT, "primary", confidence=1.0)
    a.select(CURRENT)
    await chat.sent_count(1)
    assert not a.selected.check_sources
    sent = chat.sent[0]
    assert sent["model"] == PROFILES[DEFAULT][0] and "format" not in sent["text"]
    assert not a.permission
    delta(chat, "What room?")
    end(chat)
    await a.selected.writer
    assert a.selected.opening == "What room?"


@pytest.mark.asyncio
async def test_exact_source_plan_is_private_until_terminal_and_spoken_once(call):
    a, chat, speech = call
    gap(a)
    a.propose(CURRENT, "primary", confidence=1.0)
    a.select(CURRENT)
    await asyncio.sleep(0)
    assert a.selected.check_sources and not a.selected.writer and not chat.sent
    a.confirm()
    await chat.sent_count(1)
    req = chat.sent[0]
    assert req["model"] == PROFILES[evidence.PROFILE][0] and req["service_tier"] == "fast"
    assert req["max_output_tokens"] == 768 and req["text"]["format"] == evidence.FORMAT
    records = json.loads(req["input"][1]["content"])
    assert records == evidence.evidence(a.notes, a.history[:-1], [], CURRENT)
    assert a._stall_timer is None
    delta(chat, RAW[:-3])
    delta(chat, RAW[-3:])
    await wait_for_delta(a)
    assert not a.selected.opening and not speech.sent
    end(chat)
    parts = [part async for part in a.reply(CURRENT)]
    assert parts == [ASK + " "]
    await speech.sent_count(4)
    assert [m["text"] for m in speech.sent if m.get("text", "").strip()] == parts
    assert RAW not in str(a.trace.log.call_args_list)
    finish_voice(speech)
    assert b"".join([pcm async for pcm in a.speak(parts[0])]) == PCM
    assert not [pcm async for pcm in a.speak(parts[0])]
    a.remember(ASK, False, generation=a.generation)
    assert a.history[-1] == dict(role="assistant", content=ASK)
    assert len(chat.sent) == 1 and not chat.closed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        "invalid",
        "wrong_source",
        "missing_terminal",
        "truncated",
        "mismatch",
        "disconnect",
        "early_error",
    ],
)
async def test_incomplete_unverified_or_failed_output_cannot_speak_or_retry(call, failure):
    a, chat, speech = call
    gap(a)
    a.select(CURRENT)
    a.confirm()
    await chat.sent_count(1)
    if failure == "early_error":
        chat.put(None)
    else:
        bad = json.dumps(
            dict(
                parts=[
                    dict(
                        request="room",
                        kind="current",
                        spoken="West.",
                        evidence=[dict(source=1, quote="West")],
                    )
                ]
            )
        )
        delta(chat, {"invalid": "Room one.", "wrong_source": bad}.get(failure, RAW))
        if failure == "disconnect":
            chat.put(None)
        elif failure == "missing_terminal":
            end(chat, kind="response.incomplete", status="incomplete")
        elif failure == "truncated":
            end(chat, status="incomplete")
        elif failure == "mismatch":
            end(chat, model="different-model")
        else:
            end(chat)
    await asyncio.wait_for(a.final.writer, 1)
    assert isinstance(a.final.error, ProviderFault)
    if failure in {"invalid", "wrong_source"}:
        assert not [phrase async for phrase in a.reply(CURRENT)]
        assert a.final.memory_closed and not a.final.complete
        a.trace.failure.assert_not_called()
        a.trace.log.assert_any_call("verified_reply_withheld")
    else:
        with pytest.raises(ProviderFault):
            await anext(a.reply(CURRENT))
        a.trace.failure.assert_called_once_with(a.final.error)
    assert not a.final.opening and not a.final.voiced and not speech.sent
    a.remember(ASK, False, generation=a.generation)
    assert a.history[-1] == dict(role="user", content=CURRENT)
    assert len(chat.sent) == 1 and not a.recovered
    assert len(a.meter.reservations) == 1 and len(a.llm.session.sockets) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("when", ["queued", "reading", "synthesizing", "waiting_audio"])
@pytest.mark.parametrize("cause", ["new", "resumed", "blocked", "stop", "revoked"])
async def test_superseded_checked_answer_is_never_billed_again_or_played(call, when, cause):
    a, chat, speech = call
    gap(a)
    a.select(CURRENT)
    if when == "queued":
        await a.llm.lock.acquire()
    a.confirm()
    draft = a.final
    await asyncio.sleep(0)
    if when != "queued":
        await chat.sent_count(1)
        delta(chat, RAW)
        await wait_for_delta(a)
    if when == "synthesizing":
        await a.speech.channel.lock.acquire()
    if when in {"synthesizing", "waiting_audio"}:
        end(chat)
        piece = await anext(a.reply(CURRENT))
        if when == "waiting_audio":
            await speech.sent_count(4)
    if cause == "new":
        a.clear()
        a.select(CURRENT)
    elif cause == "resumed":
        a.floor.resumed = True
    elif cause == "blocked":
        a.packet_window = PacketWindow(a.trace)
        a.packet_window.abort()
    elif cause == "stop":
        a.trace.ended = True
    else:
        a.permission = False
    if when == "queued":
        a.llm.lock.release()
    if when == "reading":
        end(chat)
    if when == "synthesizing":
        a.speech.channel.lock.release()
    if when == "waiting_audio":
        finish_voice(speech)
    async with asyncio.timeout(1):
        await asyncio.gather(draft.writer, return_exceptions=True)
        if when in {"synthesizing", "waiting_audio"}:
            assert not [part async for part in a.speak(piece)]
    assert not a.delivered and not draft.voiced
    assert len(chat.sent) == int(when != "queued")
    assert len(a.meter.reservations) == int(when != "queued") + int(when == "waiting_audio")
    assert bool(speech.sent) == (when == "waiting_audio")


def test_only_a_trusted_gap_is_a_boundary_and_hints_are_not_evidence():
    earlier = dict(role="user", content=GAP)
    marker = dict(role="system", content=GAP)
    for history in ([earlier], [marker, marker], [dict(role="system", content="Hi"), marker]):
        with pytest.raises(ValueError):
            evidence.dialogue("Notes", history, CURRENT)
    records = evidence.dialogue("Notes", [earlier, marker], CURRENT)
    body = evidence.verified_request(records, hearing="Unverified words.", interrupted=True)
    packet = json.loads(body["input"][1]["content"])
    assert "Unverified words" not in body["input"][0]["content"]
    assert packet[-1]["hearing_hint"] == "Unverified words."
    assert "hearing_hint" not in records[-1]
    assert packet[1] == dict(id=1, kind="before_user", text=GAP)
    with pytest.raises(ValueError):
        evidence.verify(
            json.dumps(
                dict(
                    parts=[
                        dict(
                            request="room",
                            kind="current",
                            spoken="Unverified words.",
                            evidence=[dict(source=2, quote="Unverified words")],
                        )
                    ]
                )
            ),
            records,
        )


@pytest.mark.asyncio
async def test_rejected_plan_preserves_next_turn_on_same_channel(call):
    a, chat, speech = call
    gap(a)
    a.select(CURRENT)
    a.confirm()
    old = a.generation
    await chat.sent_count(1)
    delta(chat, json.dumps({"parts": []}))
    end(chat)
    assert not [phrase async for phrase in a.reply(CURRENT)]
    a.remember("An invented choice.", False, generation=old)
    assert not a.delivered and not speech.sent and not a.final.released
    assert a.history[-1] == {"role": "user", "content": CURRENT}
    a.clear()
    question = "Which space?"
    a.select(question)
    a.confirm()
    assert a.generation != old
    await chat.sent_count(2)
    records = json.loads(chat.sent[-1]["input"][1]["content"])
    assert [r["kind"] for r in records][-2:] == ["after_user", "request"]
    assert records[-2]["text"] == CURRENT and records[-1]["text"] == question
    assert "invented" not in str(records)
    delta(chat, json.dumps({"parts": [dict(request="space", kind="ask", spoken=ASK, evidence=[])]}))
    end(chat)
    pieces = [p async for p in a.reply(question)]
    assert pieces == [ASK + " "]
    await speech.sent_count(4)
    finish_voice(speech)
    assert b"".join([part async for part in a.speak(pieces[0])]) == PCM
    a.remember(ASK, False, generation=a.generation)
    assert a.history[-1] == {"role": "assistant", "content": ASK}
    assert len(chat.sent) == 2
    assert a.delivered
    a.trace.failure.assert_not_called()


@pytest.mark.asyncio
async def test_provider_reason_cannot_imitate_a_local_rejection(call):
    a, chat, speech = call
    gap(a)
    a.select(CURRENT)
    a.confirm()
    await chat.sent_count(1)
    chat.put(
        dict(
            type="error", stream_id=chat.sent[-1]["stream_id"], error={"message": "invalid source plan"}
        )
    )
    with pytest.raises(ProviderFault):
        await anext(a.reply(CURRENT))
    a.trace.failure.assert_called_once()
    assert not speech.sent and not a.final.complete
