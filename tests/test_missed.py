"""No sockets or room. Simulate real PCM, recognition, delayed providers and RTC writes."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from control.admission import optional_work
from workers.adaptive import Adaptive, Released
from workers.playout import Playout
from workers.voice_input import Input
from workers.voice_streams import ProviderFault

pytestmark = pytest.mark.asyncio
VOICE = b"\x00\x08\x00\xf8" * 160
QUIET = bytes(640)
FRESH = b"\x00\x04\x00\xfc" * 2400
OLD = b"\x00\x06\x00\xfa" * 2400
OLD_REQUEST = "Who is the old request about?"
QUESTION = "Could you repeat the last part?"


class Mic(Input):
    def __init__(self):
        super().__init__(None, None, None)
        self.offset_ms = 0

    async def send(self, pcm, **kwargs):
        pass

    def event(self, event, words="", index=1, **attrs):
        self.emit(dict(event=event, transcript=words, turn_index=index, **attrs))


class Source:
    sample_rate = 24000
    num_channels = 1

    async def wait_for_playout(self):
        pass


class Call:
    def __init__(self, opts, strategy):
        self.logs, self.sent, self.spoken, self.frames, self.flushes = [], [], [], [], []
        trace = SimpleNamespace(
            ended=False, turn=8, attempt=2, log=lambda key, **fields: self.logs.append((key, fields))
        )
        spec = dict(eagerness="high", cloud_strategy=strategy, experiment=opts, notes="SECRET NOTES")
        self.agent = a = Adaptive(None, trace, spec, MagicMock())
        a.history = [{"role": "assistant", "content": "SECRET HISTORY"}]
        a.input = Mic()
        a.llm.request = self.request
        a.speech.chunks = self.voice
        self.source = Source()
        a.playout = Playout(self.capture, self.flushes.append, trace)
        self.sink = a.playout.sink(self.source)
        self.flow = a.events()
        self.question = QUESTION
        self.mode = ""
        self.paused, self.resume = asyncio.Event(), asyncio.Event()

    async def wait(self, stage):
        if self.mode == stage:
            self.paused.set()
            await self.resume.wait()

    async def request(self, body, *, before_send):
        if body["max_output_tokens"] == 16:  # Existing completion classifier, before abandonment.
            yield {"type": "response.output_text.delta", "delta": "1"}
            yield {"type": "response.completed", "response": {}}
            return
        await self.wait("before_llm")
        before_send()
        self.sent.append((body, optional_work.get()))
        if self.mode == "llm_error":
            raise ProviderFault("temporary", retryable=True)
        await self.wait("llm")
        for part in (self.question[:8], self.question[8:]):
            yield {"type": "response.output_text.delta", "delta": part}
        if self.mode == "partial":
            raise ProviderFault("text ended early", retryable=True)
        yield {"type": "response.completed", "response": {"status": "completed"}}

    async def voice(self, text, *, live=None, **kwargs):
        await self.wait("before_voice")
        if live is not None and not live():
            raise asyncio.CancelledError
        self.spoken.append((text, optional_work.get()))
        if self.mode == "voice_error":
            raise ProviderFault("temporary", retryable=True)
        yield bytes(len(FRESH)) if self.mode == "silent" else FRESH
        await self.wait("voice")
        if self.mode == "voice_partial":
            raise ProviderFault("temporary", retryable=True)

    async def capture(self, source, frame):
        assert source is self.source
        assert frame.samples_per_channel <= 240
        self.frames.append(bytes(frame.data))
        await self.wait("playing")

    async def select(self, *, resumed=True, quiet=60, words=OLD_REQUEST):
        a = self.agent
        a.input.event("StartOfTurn")
        assert await anext(self.flow) == ("start", "")
        await a.send(VOICE * 12 + QUIET * 12)
        if resumed:
            await a.send(VOICE * 4)
        await a.send(QUIET * quiet)
        a.input.event("EndOfTurn", words, audio_window_end=0.24)
        # Pull the real delayed primary end through events. No time travel for the microphone.
        self.end = asyncio.create_task(anext(self.flow))
        await asyncio.sleep(0)
        assert a.selected and a.selected.text == words and a.floor.resumed == resumed
        assert not a.final and not a.permission
        a.selected_at -= 3.1

    async def abandon(self, **kwargs):
        await self.select(**kwargs)
        assert await self.end == ("end", "")
        assert self.agent.final is self.agent.selected is None
        assert self.agent.history == [{"role": "assistant", "content": "SECRET HISTORY"}]

    async def ticket(self):
        await self.abandon()
        kind, ticket = await asyncio.wait_for(anext(self.flow), .2)
        assert kind == "missed"
        return ticket

    async def idle(self):
        async with asyncio.timeout(.5):
            while self.agent.tasks:
                await asyncio.gather(*tuple(self.agent.tasks), return_exceptions=True)
                await asyncio.sleep(0)


@asynccontextmanager
async def call(monkeypatch, *, enabled=True, strategy="adaptive"):
    # Inert strings satisfy constructor checks. All model, voice and input methods are local.
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "unused")
    opts = {"confirmed_only": True, "recover_speech": True}
    if enabled is not None:
        opts["clarify_missed"] = enabled
    c = Call(opts, strategy)
    try:
        yield c
    finally:
        c.resume.set()
        c.agent.clear()
        if hasattr(c, "end") and not c.end.done():
            c.end.cancel()
            await asyncio.gather(c.end, return_exceptions=True)
        await c.flow.aclose()
        await c.idle()
        for sink in c.agent.playout.destinations.values():
            await sink.close()


@pytest.mark.parametrize("enabled, resumed, quiet, words", [
    (None, True, 60, OLD_REQUEST), (False, True, 60, OLD_REQUEST),
    (True, False, 0, OLD_REQUEST), (True, True, 15, OLD_REQUEST),
    (True, True, 60, "Stop."),
])
async def test_only_opted_in_resumed_and_quiet(monkeypatch, enabled, resumed, quiet, words):
    async with call(monkeypatch, enabled=enabled) as c:
        await c.abandon(resumed=resumed, quiet=quiet, words=words)
        assert not getattr(c.agent, "_missed", None)
        c.agent.input.event("StartOfTurn", index=2)
        assert await anext(c.flow) == ("start", "")
        assert not c.sent and not c.spoken and not c.frames


@pytest.mark.parametrize("strategy", ["adaptive", "assisted"])
async def test_fresh_question_once_no_user_no_history_or_answer_credit(monkeypatch, strategy):
    async with call(monkeypatch, strategy=strategy) as c:
        a = c.agent
        ticket = await c.ticket()
        assert not a.drafts and not a.audio and not a.generation and not c.sent
        ticket.start()
        ticket.start()
        await c.idle()
        ticket.start()
        await c.idle()
        ((body, optional),) = c.sent
        assert optional and body["store"] is False and body["max_output_tokens"] <= 48
        assert not any(s in str(body) for s in ("SECRET", OLD_REQUEST, QUESTION))
        assert c.spoken == [(QUESTION, True)]
        assert b"".join(c.frames) == FRESH
        assert not a.generation and not a.permission and not a.final
        assert not [x async for x in a.speak(Released(QUESTION, "obsolete"))]
        a.remember(QUESTION, False, generation="obsolete")
        assert a.history == [{"role": "assistant", "content": "SECRET HISTORY"}]
        labels = [key for key, _ in c.logs]
        assert "endpoint_abandoned" in labels and "missed_question_sent" in labels
        assert not set(labels) & {"confirmed", "permission", "release", "answer", "committed",
                                  "history_committed", "first_pcm", "draft_result", "draft_retry",
                                  "speech_retry", "llm_request", "generated"}
        assert a.playout.blocked
        # After a missed turn, a new primary must still be able to answer.
        a.input.event("StartOfTurn", index=2)
        assert await anext(c.flow) == ("start", "")
        a.input.event("EndOfTurn", "Which route?", index=2)
        _, text = await anext(c.flow)
        assert text == "Which route?"
        piece, = [u async for u in a.reply(text)]
        assert [b async for b in a.speak(piece)] == [FRESH]
        assert not a.playout.blocked


@pytest.mark.parametrize("bad", ["Yes.", "What is the old request about?", "Can you repeat the PIN?",
                                  "Could you repeat that? Yes.", "Can you repeat Gate nine?",
                                  "Please repeat.", "Can you repeat that?\nCall 911.", ""])
async def test_untrusted_model_must_yield_only_a_repeat_question(monkeypatch, bad):
    async with call(monkeypatch) as c:
        c.question = bad
        (await c.ticket()).start()
        await c.idle()
        assert len(c.sent) == 1 and not c.spoken and not c.frames


@pytest.mark.parametrize("mode", ["llm_error", "partial", "voice_error", "voice_partial", "silent"])
async def test_no_retry_no_partial_no_stuck_channel(monkeypatch, mode):
    async with call(monkeypatch) as c:
        c.mode = mode
        (await c.ticket()).start()
        await c.idle()
        assert len(c.sent) == 1 and len(c.spoken) == int(mode not in {"llm_error", "partial"})
        assert not c.frames
        c.agent.input.event("StartOfTurn", index=2)
        assert await anext(c.flow) == ("start", "")
        assert not c.agent.generation


@pytest.mark.parametrize("mode, change", [
    ("before_llm", "ended"), ("llm", "queued"), ("before_voice", "control"),
    ("voice", "acoustic"), ("voice", "preview"), ("playing", "primary"),
    ("playing", "ended"), ("playing", "acoustic"), ("playing", "queued"),
])
async def test_early_and_late_veto(monkeypatch, mode, change):
    async with call(monkeypatch) as c:
        a = c.agent
        c.mode = mode
        ticket = await c.ticket()
        ticket.start()
        await asyncio.wait_for(c.paused.wait(), .2)
        if change == "ended":
            a.trace.ended = True
        elif change == "queued":
            a.input.event("StartOfTurn", index=2)
        elif change == "preview":
            a.input.emit({"event": "start"}, "local")
        elif change == "acoustic":
            await a.send(VOICE)
        elif change == "control":
            a.controls = SimpleNamespace(detected=True)
        elif change == "primary":
            a.input.event("StartOfTurn", index=2)
            assert await asyncio.wait_for(anext(c.flow), .2) == ("start", "")
        c.resume.set()
        await c.idle()
        await asyncio.sleep(0)
        assert len(c.frames) == int(mode == "playing")
        if mode == "before_llm":
            assert not c.sent
        if mode in {"before_voice", "llm"}:
            assert not c.spoken
        assert "missed_question_sent" not in [key for key, _ in c.logs]
        ticket.start()
        await c.idle()
        assert len(c.frames) == int(mode == "playing")


async def test_continuation_beats_recovery_even_at_deadline(monkeypatch):
    async with call(monkeypatch) as c:
        a = c.agent
        await c.select()
        a.input.event("StartOfTurn", index=2)
        a.input.event("EndOfTurn", "Actually, which route?", index=2)
        assert await c.end == ("end", OLD_REQUEST + " Actually, which route?")
        assert not getattr(a, "_missed", None)
        assert "endpoint_abandoned" not in [kind for kind, _ in c.logs]


async def test_single_pending_mic_fragment_vetoes_pending_dispatch(monkeypatch):
    async with call(monkeypatch) as c:
        ticket = await c.ticket()
        await c.agent.send(VOICE[:320])  # 10 ms, before the ordinary 20 ms batching threshold.
        ticket.start()
        await c.idle()
        assert not c.frames and not c.sent


@pytest.mark.parametrize("stage", ["llm", "voice", "playing"])
async def test_delayed_stop_after_acoustic_interruption_is_not_answered(monkeypatch, stage):
    async with call(monkeypatch) as c:
        a = c.agent
        c.mode = stage
        (await c.ticket()).start()
        await asyncio.wait_for(c.paused.wait(), .2)
        await a.send(VOICE * 8 + QUIET * 24)
        c.resume.set()
        await c.idle()
        a.input.event("StartOfTurn", index=2)
        assert await anext(c.flow) == ("start", "")
        a.input.event("EndOfTurn", "Stop.", index=2)
        assert await asyncio.wait_for(anext(c.flow), .25) == ("end", "")
        assert not a.selected and not a.generation and len(c.sent) == 1
        assert a.history == [{"role": "assistant", "content": "SECRET HISTORY"}]
        assert "control_stop" in [kind for kind, _ in c.logs]


async def test_old_writer_that_ignores_cancellation_cannot_reopen_a_new_lane(monkeypatch):
    async with call(monkeypatch) as c:
        a = c.agent
        old_request = c.request
        a.confirmed_only = False
        a.text_only = False
        blocked, release = asyncio.Event(), asyncio.Event()

        async def stubborn(body, **kw):
            if body["max_output_tokens"] != 256:
                async for event in old_request(body, **kw):
                    yield event
                return
            blocked.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                pass
            yield {"type": "response.output_text.delta", "delta": "The stale answer."}
            yield {"type": "response.completed", "response": {}}

        a.llm.request = stubborn
        await c.select()
        await asyncio.wait_for(blocked.wait(), .2)
        a.planner.audible_candidate = MagicMock(return_value=True)
        assert await c.end == ("end", "")
        a.planner.audible_candidate = MagicMock(return_value=True)
        _, ticket = await anext(c.flow)
        ticket.start()
        await c.idle()
        assert not a.audio and not a.drafts
        assert c.spoken == [(QUESTION, True)] and b"".join(c.frames) == FRESH


async def test_old_rtc_packet_drains_before_recovery_and_never_reopens_sdk(monkeypatch):
    from livekit import rtc

    async with call(monkeypatch) as c:
        c.mode = "playing"
        pcm = rtc.AudioFrame(OLD, 24000, 1, len(OLD) // 2)
        inflight = asyncio.create_task(c.sink.write(pcm))
        await c.paused.wait()
        assert len(c.frames) == 1
        ticket = await c.ticket()
        ticket.start()
        async with asyncio.timeout(.2):
            while not c.agent.playout.blocked:
                await asyncio.sleep(0)
        await c.sink.write(pcm)
        assert len(c.frames) == 1 and c.flushes
        c.resume.set()
        await inflight
        await c.idle()
        assert b"".join(c.frames[1:]) == FRESH
        assert len(c.flushes) >= 2
        await c.sink.write(pcm)
        assert b"".join(c.frames[1:]) == FRESH


@pytest.mark.parametrize("issue", ["expired", "backlog", "second_sink", "no_sink", "failed", "ended"])
async def test_expired_or_unusable_handoff_keeps_call_private(monkeypatch, issue):
    async with call(monkeypatch) as c:
        a = c.agent
        ticket = await c.ticket()
        if issue == "expired":
            ticket.created -= 1
        elif issue == "backlog":
            a.packet_window = SimpleNamespace(blocked=True)
        elif issue == "second_sink":
            a.playout.sink(Source())
        elif issue == "no_sink":
            a.playout.destinations.clear()
        elif issue == "failed":
            a.input.failed = True
        else:
            a.trace.ended = True
        ticket.start()
        await c.idle()
        assert not c.sent and not c.spoken and not c.frames


@pytest.mark.parametrize("mode, enabled", [("adaptive", "true"), ("assisted", 1), ("hybrid", True),
                                          ("openai", True), ("local-voice", True)])
async def test_experiment_requires_boolean_and_flash(mode, enabled):
    with pytest.raises(ValueError, match="Missed speech"):
        Adaptive(None, None, {"cloud_strategy": mode, "eagerness": "high",
                 "experiment": {"clarify_missed": enabled}}, None)


async def test_sdk_late_write_cannot_play_during_question_generation(monkeypatch):
    from livekit import rtc

    async with call(monkeypatch) as c:
        c.mode = "llm"
        (await c.ticket()).start()
        await c.paused.wait()
        await c.sink.write(rtc.AudioFrame(OLD, 24000, 1, len(OLD) // 2))
        assert not c.frames
        c.resume.set()
        await c.idle()
        assert b"".join(c.frames) == FRESH


async def test_withdrawn_sink_before_tts_does_not_move_question_to_new_generation(monkeypatch):
    async with call(monkeypatch) as c:
        c.mode = "llm"
        (await c.ticket()).start()
        await c.paused.wait()
        c.sink.clear()
        c.resume.set()
        await c.idle()
        assert not c.spoken and not c.frames


async def test_native_cancel_is_synchronous_and_does_not_drop_the_replacement(monkeypatch):
    from livekit import rtc

    async with call(monkeypatch) as c:
        c.mode = "playing"
        (await c.ticket()).start()
        await c.paused.wait()
        previous = c.sink.generation
        await c.agent.send(VOICE[:320])
        assert c.sink.generation != previous
        c.agent.clear()
        c.agent.playout.authorize()
        # No event-loop yield before capturing the replacement's generation.
        pending = c.sink.write(rtc.AudioFrame(OLD, 24000, 1, len(OLD) // 2))
        c.resume.set()
        await pending
        await c.idle()
        assert b"".join(c.frames[1:]) == OLD


@pytest.mark.parametrize("text, accepted", [
    ("Could you repeat what I said?", False),
    ("Would you repeat what you missed?", False),
    ("Would you repeat the last few words?", True),
    ("Could you say that again, please?", True),
    ("Could you repeat what I missed?", True),
    ("Could you please repeat the last part of what you said?", True),
])
async def test_live_output_is_an_unmodified_request_to_repeat_the_callers_words(monkeypatch, text, accepted):
    async with call(monkeypatch) as c:
        c.question = text
        (await c.ticket()).start()
        await c.idle()
        assert c.spoken == ([(text, True)] if accepted else [])


@pytest.mark.parametrize("fault", ["odd", "oversize", "click", "truncated", "budget", "capacity"])
async def test_optional_work_failure_never_releases_noise_or_retries(monkeypatch, fault):
    async with call(monkeypatch) as c:
        a = c.agent
        ticket = await c.ticket()
        if fault == "budget":
            a.meter.reserve.side_effect = RuntimeError("budget")
        elif fault == "capacity":
            a.speech.spare = lambda: False
        else:
            async def bad_voice(text, *, live):
                c.spoken.append((text, optional_work.get()))
                if fault == "odd":
                    yield FRESH + b"x"
                elif fault == "oversize":
                    yield FRESH * 26
                elif fault == "click":
                    yield b"\x00\x08" + bytes(len(FRESH) - 2)
                else:
                    yield FRESH[:480]

            a.speech.chunks = bad_voice
        ticket.start()
        await c.idle()
        assert not c.frames
        assert len(c.sent) == len(c.spoken) == int(fault not in {"budget", "capacity"})
        assert not a._missed and not a.selected and not a.generation


async def test_late_fault_cannot_spend_the_next_matching_openings_retry(monkeypatch):
    async with call(monkeypatch) as c:
        a = c.agent
        a.recover_speech = False
        await c.select()
        # An ordinary private draft was voiced when the acoustic hold still
        # had no evidence of a continuation. Its provider drains very late.
        entered = asyncio.Event()

        async def draining(text, *, live=None):
            entered.set()
            while not c.resume.is_set():
                try:
                    await c.resume.wait()
                except asyncio.CancelledError:
                    continue
            if text:
                raise ProviderFault("retired", retryable=True)
            yield OLD

        a.speech.chunks = draining
        a.selected.opening = QUESTION
        a.render(QUESTION, a.selected)
        await entered.wait()
        assert await c.end == ("end", "")
        _, ticket = await anext(c.flow)
        a.input.event("StartOfTurn", index=2)
        assert await anext(c.flow) == ("start", "")
        ticket.start()
        a.select("What did you say?")
        a.selected.opening = QUESTION
        c.resume.set()
        await c.idle()
        assert not a.recovered and not c.frames
        assert "speech_retry" not in [kind for kind, _ in c.logs]

@pytest.mark.parametrize("mode, why", [
    ("reject", "rejected_question"),
    ("long", "question_too_long"),
    ("silent", "no_audio"),
    ("llm", "revoked"),
])
async def test_missing_question_has_one_private_diagnostic(monkeypatch, mode, why):
    async with call(monkeypatch) as c:
        c.mode = mode
        if mode in ("reject", "long"):
            c.question = "Can you repeat the private name?" if mode == "reject" else "x" * 101
        ticket = await c.ticket()
        ticket.start()
        if mode == "llm":
            await asyncio.wait_for(c.paused.wait(), .2)
            ticket.cancel()
            ticket.cancel()
            c.resume.set()
        await c.idle()
        report, = [v for k, v in c.logs if k == "missed_question_skipped"]
        assert report["reason"] == why
        assert set(report) == {"epoch", "stage", "reason"}
        assert not c.frames and c.agent.history[-1]["content"] != c.question
        assert "private name" not in str(c.logs)


@pytest.mark.parametrize("stage", ["llm", "voice", "playing"])
@pytest.mark.parametrize("queued", [True, False])
async def test_empty_flux_updates_while_idle_do_not_cancel_the_question(monkeypatch, stage, queued):
    async with call(monkeypatch) as c:
        a = c.agent
        c.mode = stage
        ticket = await c.ticket()
        ticket.start()
        await asyncio.wait_for(c.paused.wait(), .2)
        # Flux continues sending empty Update records during quiet even
        # before the next StartOfTurn. Neither queued nor read is a new turn.
        for _ in range(3):
            a.input.event("Update", index=2, end_of_turn_confidence=.06)
        if not queued:
            c.end = asyncio.create_task(anext(c.flow))
            await asyncio.sleep(0)
            assert a.input.inbox.empty() and not c.end.done()
        c.resume.set()
        await c.idle()
        assert b"".join(c.frames) == FRESH
        assert "missed_question_sent" in [key for key, _ in c.logs]
        a.input.event("StartOfTurn", index=2)
        assert await (anext(c.flow) if queued else c.end) == ("start", "")


@pytest.mark.parametrize("kind,words", [
    ("Update", "Wait"), ("StartOfTurn", ""), ("TurnResumed", ""), ("EndOfTurn", ""),
    ("EagerEndOfTurn", ""), ("other", ""),
])
async def test_idle_updates_cannot_hide_activity_in_the_queue(monkeypatch, kind, words):
    async with call(monkeypatch) as c:
        a = c.agent
        c.mode = "voice"
        (await c.ticket()).start()
        await asyncio.wait_for(c.paused.wait(), .2)
        a.input.event("Update", index=2)
        a.input.event(kind, words, index=2)
        for _ in range(4):
            a.input.event("Update", index=2)
        c.resume.set()
        await c.idle()
        assert not c.frames


@pytest.mark.parametrize("signal", ["quiet", "voice", "unknown", "backlog", "quiet_and_voice"])
async def test_unprocessed_sdk_pcm_is_safe_only_when_provably_quiet(monkeypatch, signal):
    from workers.packet_window import PacketWindow

    async with call(monkeypatch) as c:
        a = c.agent
        ticket = await c.ticket()
        a.packet_window = window = PacketWindow(a.trace, check_quiet=True)
        at = a.floor.total
        for i in range(52 if signal == "backlog" else 4):
            sound = signal == "voice" or (signal == "quiet_and_voice" and i == 1)
            pcm = memoryview(VOICE if sound else QUIET).cast("h")[:160]
            window.arrive(160, pcm=None if signal == "unknown" else pcm)
        ticket.start()
        await c.idle()
        assert (b"".join(c.frames) == FRESH) == (signal == "quiet")
        assert a.floor.total == at and window.pending >= 640


@pytest.mark.parametrize("signal", ["quiet", "voice", "fragment"])
async def test_microphone_batch_hidden_speech_stops_pending_work(monkeypatch, signal):
    async with call(monkeypatch) as c:
        c.mode = "voice"
        (await c.ticket()).start()
        await asyncio.wait_for(c.paused.wait(), .2)
        pcm = QUIET * 3
        if signal == "voice":
            pcm += VOICE + QUIET * 4
        if signal == "fragment":
            pcm += b"\x07"
        await c.agent.send(pcm)
        c.resume.set()
        await c.idle()
        assert (b"".join(c.frames) == FRESH) == (signal == "quiet")



@pytest.mark.parametrize("old_command,final_text", [
    ("Stop.", "Stop."), ("Wait", "Wait please."), ("Stop.", "Stop which recording?"),
])
async def test_delayed_recognition_end_after_an_interrupted_question(monkeypatch, old_command, final_text):
    async with call(monkeypatch) as c:
        a = c.agent
        a.native_end = True
        c.mode = "playing"
        (await c.ticket()).start()
        await asyncio.wait_for(c.paused.wait(), .2)
        await a.send(VOICE * 8)
        c.resume.set()
        await c.idle()
        a.input.event("StartOfTurn", old_command, index=2)
        assert await anext(c.flow) == ("start", "")
        await a.send(QUIET * 85)
        a.input.event("Update", old_command, index=2)
        a.input.event("EndOfTurn", final_text, index=2)
        stop = not final_text.endswith("?")
        assert await asyncio.wait_for(anext(c.flow), .4) == ("end", "" if stop else final_text)
        if stop:
            assert not a.final and not a.drafts
            assert len([e for e, v in c.logs if e == "control_stop"]) == 1
            a.input.event("StartOfTurn", index=3)
            assert await anext(c.flow) == ("start", "")
            a.input.event("EndOfTurn", "Where do I stop?", index=3)
            assert await asyncio.wait_for(anext(c.flow), .4) == ("end", "Where do I stop?")


async def test_deferred_sdk_frame_after_successful_recovery_is_rejected(monkeypatch):
    from livekit import rtc

    async with call(monkeypatch) as c:
        a = c.agent
        (await c.ticket()).start()
        await c.idle()
        assert b"".join(c.frames) == FRESH
        c.frames.clear()
        stale = c.sink.write(rtc.AudioFrame(OLD, 24000, 1, len(OLD) // 2))
        a.input.event("StartOfTurn", index=2)
        assert await anext(c.flow) == ("start", "")
        a.input.event("EndOfTurn", "Where is the entrance?", index=2)
        _, words = await anext(c.flow)
        piece, = [p async for p in a.reply(words)]
        assert [b async for b in a.speak(piece)] == [FRESH]
        await stale
        await c.sink.write(rtc.AudioFrame(FRESH, 24000, 1, len(FRESH) // 2))
        assert b"".join(c.frames) == FRESH



@pytest.mark.parametrize("stage", ["llm", "voice", "playing"])
@pytest.mark.parametrize("failure", ["fault", "cancel", "close"])
async def test_lost_reader_revokes_recovery(monkeypatch, stage, failure):
    async with call(monkeypatch) as c:
        c.mode = stage
        ticket = await c.ticket()
        ticket.start()
        await asyncio.wait_for(c.paused.wait(), .2)
        if failure == "fault":
            c.agent.input.emit(ProviderFault("recognition disconnected"))
            with pytest.raises(ProviderFault):
                await anext(c.flow)
            assert c.agent.input.failed
        elif failure == "cancel":
            read = asyncio.create_task(anext(c.flow))
            await asyncio.sleep(0)
            read.cancel()
            with pytest.raises(asyncio.CancelledError):
                await read
        else:
            await c.flow.aclose()
        assert not ticket.live()
        c.resume.set()
        await c.idle()
        assert len(c.frames) == int(stage == "playing")
        assert "missed_question_sent" not in [k for k, v in c.logs]


async def test_reader_closing_between_empty_end_and_question(monkeypatch):
    async with call(monkeypatch) as c:
        await c.abandon()
        ticket = c.agent._missed
        assert ticket is not None
        await c.flow.aclose()
        ticket.start()
        await c.idle()
        assert not c.sent and not c.frames



@pytest.mark.parametrize("mode", ["half", "full", "queued"])
@pytest.mark.parametrize("level,quiet", [(85, True), (86, False), (600, False), (None, True)])
async def test_recovery_does_not_learn_caller_voice_as_background(monkeypatch, mode, level, quiet):
    from array import array

    from workers.packet_window import PacketWindow

    async with call(monkeypatch) as c:
        a = c.agent
        ticket = await c.ticket()
        # A quiet sound can have infrequent large peaks. Compute centered RMS
        # across all 160 samples. Apply the same bound before and after batching.
        data = [-level, level] * 80 if level else [-120, 120, 0, 0, 0] * 32
        frame = memoryview(array("h", data))
        assert not a.floor.noise
        if mode == "queued":
            a.packet_window = PacketWindow(a.trace, check_quiet=True)
            a.packet_window.arrive(160, pcm=frame)
        else:
            await a.send(frame.tobytes() * (1 if mode == "half" else 2))
        ticket.start()
        await c.idle()
        assert (b"".join(c.frames) == FRESH) == quiet
        assert not a.floor.noise

