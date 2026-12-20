import asyncio
import math
import struct
from unittest.mock import MagicMock

import pytest

from control.budget import CloudMeter
from workers.adaptive import Adaptive
from workers.voice_input import Input
from workers.voice_streams import ProviderFault

pytestmark = pytest.mark.asyncio
AUDIBLE = struct.pack("<480h", *(round(1700 * math.sin(i / 6)) for i in range(480)))
SILENCE = b"\0" * 320


class Mic(Input):
    def __init__(self):
        super().__init__(None, MagicMock(), None)
        self.sent = []
        self.forced = []
        self.offset_ms = 0

    async def send(self, pcm, **settings):
        self.sent.append(pcm)

    async def force(self, index):
        self.forced.append(index)
        return True

    def event(self, event, text="", turn=1, **kw):
        self.emit(dict(event=event, turn_index=turn, transcript=text, **kw))


class Talk:
    def __init__(self):
        self.calls = []

    def spare(self):
        return True

    async def chunks(self, text):
        self.calls.append(text)
        yield AUDIBLE


@pytest.fixture
def agent(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "unused")
    meter = CloudMeter(tmp_path / "test.sqlite")
    c = Adaptive(None, MagicMock(), {"eagerness": "high", "cloud_strategy": "adaptive"}, meter)
    c.input, c.speech = Mic(), Talk()

    async def model(body, *, before_send):
        before_send()
        q = body["input"][-1]["content"]
        if body["max_output_tokens"] == 16:
            text = "1" if "?" in q else "0"
        elif "other_hearing" in q:
            text = "I need to confirm that."
        else:
            text = "Use the east door." if q.rfind("east") > q.rfind("west") else "Use the west door."
        yield {"type": "response.output_text.delta", "delta": text}
        yield {"type": "response.completed", "response": {}}

    c.llm.request = model
    yield c
    c.clear()
    meter.close()


async def drain(c):
    async with asyncio.timeout(2):
        while c.tasks:
            await asyncio.gather(*tuple(c.tasks), return_exceptions=True)
            await asyncio.sleep(0)  # let the task-removal callbacks run


async def test_preview_cannot_authorize_speech_and_changed_evidence_invalidates(agent):
    c = agent
    a = "Which shelter has space?"
    c.propose(a, "primary", eager=True)
    await drain(c)
    phrase = c.speech.calls[0]
    assert not [x async for x in c.speak(phrase)]
    c.propose("Which shelter has spice?", "secondary", eager=True)
    c.propose("Which center has space?", "secondary", eager=True)
    c.select(a)
    c.confirm()
    with pytest.raises(RuntimeError):
        await anext(c.reply("Different request"))
    answer, = [s async for s in c.reply(a)]
    assert answer == "I need to confirm that. "
    assert not [x async for x in c.speak(phrase)]
    assert not [x async for x in c.speak(str(answer))]
    assert [x async for x in c.speak(answer)] == [AUDIBLE]
    assert not [x async for x in c.speak(answer)]
    await drain(c)


async def test_continuation_before_forced_end_ack_joins_and_only_latest_can_speak(agent):
    c = agent
    mic = c.input
    stream = c.events()
    mic.event("StartOfTurn")
    assert await anext(stream) == ("start", "")
    mic.event("Update", "Is there an east door?", end_of_turn_confidence=0.7, audio_window_end=0.3)
    pending = asyncio.create_task(anext(stream))
    await asyncio.sleep(0.01)
    await c.send(AUDIBLE[:320] * 10 + SILENCE * 24)
    assert mic.forced == [1]
    await c.send(AUDIBLE[:320] * 5 + SILENCE)
    mic.event("EndOfTurn", "Is there an east door?")
    await asyncio.sleep(0.025)
    assert not pending.done()
    mic.event("StartOfTurn", turn=2)
    mic.event("EndOfTurn", "I mean west.", turn=2)
    await asyncio.sleep(0.01)
    await c.send(SILENCE * 120)
    kind, text = await asyncio.wait_for(pending, 1)
    assert kind == "end" and text == "Is there an east door? I mean west."
    assert c.history == [{"role": "user", "content": text}]
    answer, = [p async for p in c.reply(text)]
    assert answer == "Use the west door. "
    assert not [x async for x in c.speak("Use the east door.")]
    assert [x async for x in c.speak(answer)] == [AUDIBLE]
    await stream.aclose()
    await drain(c)


async def test_wait_for_decoded_audio_not_old_text(agent):
    c = agent
    stream = c.events()
    c.input.event("StartOfTurn")
    await anext(stream)
    c.input.event("Update", "Which door faces east?", end_of_turn_confidence=0.8, audio_window_end=0.05)
    task = asyncio.create_task(anext(stream))
    await asyncio.sleep(0.01)
    await c.send(AUDIBLE[:320] * 40 + SILENCE * 48)
    assert c.input.forced == []
    c.input.event("Update", "Which door faces west?", end_of_turn_confidence=0.9, audio_window_end=0.68)
    await asyncio.sleep(0.01)
    await c.send(SILENCE * 4)
    assert c.input.forced == [1]
    c.input.event("EndOfTurn", "Which door faces west?")
    assert await asyncio.wait_for(task, 1) == ("end", "Which door faces west?")
    assert all(len(x) == 640 for x in c.input.sent)
    await drain(c)
    await stream.aclose()


async def test_delayed_preview_and_duplicate_final_cannot_open_a_turn(agent):
    c = agent
    stream = c.events()
    c.input.event("StartOfTurn")
    assert await anext(stream) == ("start", "")
    await c.send(SILENCE * 32)
    c.input.event("EndOfTurn", "Which door faces east?")
    assert await anext(stream) == ("end", "Which door faces east?")
    c.input.event("EndOfTurn", "Again?")
    c.input.emit(dict(event="Update", transcript="Which door faces west?"), "secondary")
    c.input.event("StartOfTurn", turn=2)
    assert await anext(stream) == ("start", "")
    assert not c.drafts and c.final is None
    assert not [x async for x in c.speak("Use the east door.")]
    await stream.aclose()
    await drain(c)


@pytest.mark.parametrize("after_audio", [False, True])
async def test_retry_once_only_before_pcm(agent, after_audio):
    c = agent
    attempts = []
    delivered = asyncio.Event()

    async def flaky(text):
        attempts.append(text)
        if after_audio:
            yield AUDIBLE
            await delivered.wait()
        if len(attempts) == 1:
            raise ProviderFault("interrupted", retryable=True)
        yield AUDIBLE

    c.speech.chunks = flaky
    text = "Which door faces west?"
    c.select(text)
    c.confirm()
    answer = await anext(c.reply(text))
    stream = c.speak(answer)
    if after_audio:
        assert await anext(stream) == AUDIBLE
        delivered.set()
        with pytest.raises(ProviderFault):
            await anext(stream)
        assert len(attempts) == 1
    else:
        assert [x async for x in stream] == [AUDIBLE]
        assert len(attempts) == 2
    await drain(c)


async def test_interrupt_unblocks_old_reply_without_leaking_or_speaking(agent):
    c = agent
    block = asyncio.Event()

    async def slow(body, **kw):
        await block.wait()
        yield {"type": "response.output_text.delta", "delta": "Late."}

    c.llm.request = slow
    c.select("Where are we?")
    c.confirm()
    old = asyncio.create_task(anext(c.reply("Where are we?"), None))
    await asyncio.sleep(0.01)
    c.clear()
    assert await asyncio.wait_for(old, 1) is None
    await drain(c)
    assert not c.speech.calls


async def test_voice_failure_without_pcm_stays_failure(agent):
    async def nothing(text):
        yield SILENCE

    agent.speech.chunks = nothing
    agent.select("Where are we?")
    agent.confirm()
    answer = await anext(agent.reply("Where are we?"))
    with pytest.raises(ProviderFault):
        await anext(agent.speak(answer))
    await drain(agent)


@pytest.mark.parametrize("actual", ["No.", "Wait.", "Hmm?", "Mm-hmm, stop."])
async def test_nonlexical_backchannel_does_not_swallow_correction(agent, actual):
    c = agent
    c.playout = MagicMock()
    c.playout.recently_audible.return_value = True
    c.select("Where is the entrance?")
    c.confirm()
    await drain(c)
    stream = c.events()
    c.input.event("StartOfTurn", "Hmm.", turn=2)
    c.input.event("EndOfTurn", "Hmm.", turn=2)
    c.input.event("StartOfTurn", "Mm-hmm.", turn=3)
    c.input.event("Update", actual, turn=3)
    assert await asyncio.wait_for(anext(stream), 1) == ("start", "")
    assert c.finished == 2
    assert c.turn == 3
    c.playout.interrupt.assert_called_once()
    assert c.final is None
    assert c.history == [{"role": "user", "content": "Where is the entrance?"}]
    await stream.aclose()
    await drain(c)


async def test_delayed_backchannel_cannot_consume_newer_turn(agent):
    c = agent
    c.playout = MagicMock()
    c.select("Where is the entrance?")
    c.confirm()
    await drain(c)
    stream = c.events()
    c.input.event("StartOfTurn", "Hmm.", turn=2)
    c.input.event("StartOfTurn", "No.", turn=3)
    c.input.event("EndOfTurn", "No, the other entrance.", turn=2)
    c.input.event("EndOfTurn", "No, the west one.", turn=3)
    assert await anext(stream) == ("start", "")
    await c.send(SILENCE * 122)
    assert await asyncio.wait_for(anext(stream), 1) == ("end", "No, the west one.")
    assert c.interjection is None
    await stream.aclose()
    await drain(c)


async def test_one_replacement_per_answer_even_when_both_services_fail(agent):
    c = agent
    models = []
    voices = []

    async def model(body, **kwargs):
        models.append(body)
        if len(models) == 1:
            raise ProviderFault("transient", retryable=True)
        yield {"type": "response.output_text.delta", "delta": "This is correct."}
        yield {"type": "response.completed", "response": {}}

    async def voice(text):
        voices.append(text)
        if len(voices) == 1:
            raise ProviderFault("transient", retryable=True)
        yield AUDIBLE

    c.llm.request = model
    c.speech.chunks = voice
    c.select("Which entrance is accessible?")
    c.confirm()
    answer = await anext(c.reply(c.final.text))
    with pytest.raises(ProviderFault):
        await anext(c.speak(answer))
    await drain(c)
    assert len(models) == 2
    assert len(voices) == 1


@pytest.mark.parametrize("fault_stage", ["text", "voice"])
async def test_private_transient_recovers_only_when_selected_before_output(agent, fault_stage):
    c = agent
    models = []
    voices = []

    async def model(body, **kwargs):
        models.append(body)
        if len(models) == 1 and fault_stage == "text":
            raise ProviderFault("transient", retryable=True)
        yield {"type": "response.output_text.delta", "delta": "This is correct."}
        yield {"type": "response.completed", "response": {}}

    async def voice(text):
        voices.append(text)
        if len(voices) == 1 and fault_stage == "voice":
            raise ProviderFault("transient", retryable=True)
        yield AUDIBLE

    c.llm.request = model
    c.speech.chunks = voice
    q = "Which entrance is accessible?"
    c.propose(q, "primary", eager=True)
    await drain(c)
    assert len(models) == 1 and len(voices) == int(fault_stage == "voice")
    c.select(q)
    c.confirm()
    answer = await anext(c.reply(q))
    assert [x async for x in c.speak(answer)] == [AUDIBLE]
    await drain(c)
    assert len(models) + len(voices) == 3


async def test_never_retry_rejected_or_partial_model_output(agent):
    c = agent
    requests = []

    async def model(body, **kwargs):
        requests.append(body)
        yield {"type": "response.output_text.delta", "delta": "Partial"}
        raise ProviderFault("provider unavailable", retryable=True)

    c.llm.request = model
    c.select("Is the crossing closed?")
    c.confirm()
    with pytest.raises(ProviderFault):
        await anext(c.reply(c.final.text))
    await drain(c)
    assert len(requests) == 1
    assert not c.speech.calls


@pytest.mark.parametrize("mode", ["confirmed_only", "text_only"])
async def test_control_arms_do_not_issue_premature_requests(agent, mode):
    c = agent
    c.confirmed_only = mode == "confirmed_only"
    c.text_only = True
    q = "Where does the path lead?"
    c.propose(q, "primary", eager=True)
    await drain(c)
    assert not c.speech.calls
    c.select(q)
    await drain(c)
    assert c.selected.has_token == (mode == "text_only")
    assert not c.speech.calls
    assert not c._can_commit()
    await c.send(SILENCE * 30)
    c._can_commit()
    await drain(c)
    assert c._can_commit()
    assert c.permission
    c.confirm()
    answer = await anext(c.reply(q))
    assert [s async for s in c.speak(answer)] == [AUDIBLE]
    assert len(c.speech.calls) == 1


async def test_native_mode_does_not_send_automatic_boundary(agent):
    c = agent
    c.native_end = True
    c.active = True
    c.words = 5
    c.decoded_ms = 700
    c.turn = 1
    c.eager = True
    c.current_text = "Is the footpath closed?"
    await c.send(SILENCE * 40)
    assert not c.input.forced


@pytest.mark.parametrize("resumed", [True, False])
async def test_unresolved_endpoint_skips_stale_answer_and_keeps_call_alive(agent, resumed):
    c = agent
    c.select("Which bus goes downtown?")
    await drain(c)
    c.floor.resumed = resumed
    c.floor.quiet = 0
    c.selected_at -= 4
    flow = c.events()
    assert await asyncio.wait_for(anext(flow), 1) == ("end", "")
    assert not c.history and not c.final and not c.drafts and not c.audio
    c.input.event("StartOfTurn", "Instead", turn=2)
    assert await anext(flow) == ("start", "")
    c.floor.quiet = 1200
    c.input.event("EndOfTurn", "Where do I buy tickets?", turn=2)
    assert await asyncio.wait_for(anext(flow), 1) == ("end", "Where do I buy tickets?")
    await flow.aclose()
    await drain(c)


@pytest.mark.parametrize("stage", ["text", "voice"])
async def test_refused_speculation_gets_one_chance_on_confirmed_capacity(agent, stage):
    from control.admission import optional_work
    from workers.voice_streams import NotAdmitted

    c = agent
    work = []

    async def model(body, **kwargs):
        work.append(("text", optional_work.get()))
        if stage == "text" and optional_work.get():
            raise NotAdmitted()
        yield {"type": "response.output_text.delta", "delta": "Use the third entrance."}
        yield {"type": "response.completed", "response": {}}

    async def speech(text):
        work.append(("voice", optional_work.get()))
        if stage == "voice" and optional_work.get():
            raise NotAdmitted()
        yield AUDIBLE

    c.llm.request = model
    c.speech.chunks = speech
    question = "Which entrance is open?"
    c.propose(question, "primary", eager=True)
    await drain(c)
    c.select(question)
    c.confirm()
    answer = await anext(c.reply(question))
    assert [x async for x in c.speak(answer)] == [AUDIBLE]
    assert work.count((stage, False)) == 1 and work.count((stage, True)) == 1
    assert not c.recovered  # no prior submission was sent for the denied lane
    await drain(c)


async def test_conditional_answer_is_held_during_a_correction(agent):
    c = agent
    q = "Is a refund possible?"

    async def model(*a, **kw):
        yield {"type": "response.output_text.delta", "delta": "Yes, unless the item was used."}
        yield {"type": "response.completed", "response": {}}

    c.llm.request = model
    c.select(q)
    await drain(c)
    c.floor.quiet = 480
    assert not c._can_commit()
    assert c.final is None
    assert c._start(2) is False
    assert c.carry == q
    assert not c.audio and not c.history
    await drain(c)


async def test_deferred_voice_rechecks_current_input_after_quiet(agent):
    c = agent
    c.active = True
    q = "Which path leads to east?"
    c.propose(q, "local")
    await drain(c)
    assert not c.speech.calls
    await c.send(SILENCE * 10)
    await drain(c)
    assert c.speech.calls == ["Use the east door."]
    assert c.final is None


async def test_optional_local_voice_uses_same_english_primary_without_cloud_synthesis(
    tmp_path, monkeypatch
):
    from workers.assisted import Assisted
    from workers.hybrid import HybridSpeech

    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    meter = CloudMeter(tmp_path / "local-voice.sqlite")
    try:
        c = Adaptive(None, MagicMock(), {"eagerness": "high", "cloud_strategy": "local-voice"}, meter)
        assert isinstance(c.input, Assisted) and isinstance(c.speech, HybridSpeech)
        assert c.speech.model == "phonon-31m-en"
        await c.speech.close()
    finally:
        meter.close()


async def test_plain_capability_limit_has_no_extra_policy_pause(agent):
    c = agent

    async def model(*args, **kwargs):
        yield {"type": "response.output_text.delta", "delta": "I can’t access your laptop."}
        yield {"type": "response.completed", "response": {}}

    c.llm.request = model
    c.select("Can you open my latest file?")
    await drain(c)
    c.floor.quiet = 270
    assert c._can_commit()


async def test_background_does_not_preempt_private_voice_slot(agent):
    c = agent
    c.select("I have a question about my ticket.")
    await drain(c)
    assert not c.speech.calls
    assert not c.permission
    c.floor.quiet = 1100
    c._can_commit()
    await drain(c)
    assert len(c.speech.calls) == 1


async def test_tailed_primary_final_keeps_live_call_responsive(agent):
    c = agent
    s = "Which door leads east?"
    c.input.event("StartOfTurn", "Which")
    flow = c.events()
    assert await anext(flow) == ("start", "")
    voiced = struct.pack("<320h", *([600, -600] * 160))
    await c.send(voiced * 10)
    c.input.event("EndOfTurn", s, audio_window_end=0.19, trigger="model")
    pending = asyncio.create_task(anext(flow))
    await asyncio.sleep(0.02)
    await c.send(voiced * 3)
    assert not pending.done()
    await c.send(SILENCE * 28)
    assert await asyncio.wait_for(pending, 0.25) == ("end", s)
    await flow.aclose()
    await drain(c)


async def test_flash_protects_numeric_speech_without_modifying_approved_text(monkeypatch):
    from workers.voice_output import Flash

    monkeypatch.setenv("ELEVENLABS_API_KEY", "unused")
    voice = Flash(None, MagicMock(), MagicMock())
    assert voice.channel.params["apply_text_normalization"] == "on"
    submitted = []

    async def fake(text, *, before_send):
        submitted.append(text)
        before_send()
        yield {"audio": "AQI="}

    voice.channel.request = fake
    phrase = "The distance is 3.02 km."
    assert [block async for block in voice.chunks(phrase)] == [b"\x01\x02"]
    assert submitted == [phrase] and voice.meter.reserve.call_count == 1
    await voice.close()


@pytest.mark.parametrize(
    "initial,partial", [("", "Mmm hmm."), ("", "Mm-hmm."), ("Mmm hmm.", "Mmm hmm.")]
)
async def test_acknowledgment_with_empty_start_preserves_playback(agent, initial, partial):
    c = agent
    c.playout = MagicMock()
    c.playout.recently_audible.return_value = True
    c.select("Where is the entrance?")
    c.confirm()
    await drain(c)
    stream = c.events()
    c.input.event("StartOfTurn", initial, turn=2)
    c.input.event("Update", partial, turn=2)
    c.input.event("EndOfTurn", partial, turn=2)
    c.input.event("StartOfTurn", "Wait.", turn=3)
    assert await asyncio.wait_for(anext(stream), 1) == ("start", "")
    assert c.turn == 3 and c.finished == 2
    c.playout.resume.assert_called()
    c.playout.interrupt.assert_called_once()
    await stream.aclose()


async def test_stale_speech_generator_cannot_consume_matching_next_phrase(agent):
    c = agent
    q = "Which door is to the east?"
    c.select(q)
    c.confirm()
    await drain(c)
    answer = await anext(c.reply(q))
    late = c.speak(answer)
    c.clear()
    c.select(q)
    c.confirm()
    await drain(c)
    replacement = await anext(c.reply(q))
    assert replacement == answer
    assert not [p async for p in late]
    assert [p async for p in c.speak(replacement)] == [AUDIBLE]


async def test_stale_speculative_synthesis_cannot_be_promoted_by_unrelated_selection(agent):
    from workers.adaptive import Draft

    c = agent
    q = "Where is the west exit?"
    old = Draft(q, q)
    c.planner.audible_candidate = MagicMock(return_value=True)
    c._publish(old, "Use the west door.")
    c.select("Where is the east exit?")
    await drain(c)
    assert "Use the west door." not in c.speech.calls
    assert c.speech.calls == ["Use the east door."]


async def test_delayed_request_and_text_cannot_claim_the_same_next_answer(agent):
    c = agent
    question = "Where is the east entrance?"
    c.select(question)
    c.confirm()
    late = c.reply(question)
    old = [s async for s in c.reply(question)]
    await drain(c)
    c.clear()
    c.playout = MagicMock()
    c.select(question)
    c.confirm()
    assert not [s async for s in late]
    new = [s async for s in c.reply(question)]
    assert new == old and old[0].generation != new[0].generation
    for text in (old[0], str(new[0]), new[0].strip()):
        assert not [p async for p in c.speak(text)]
    c.playout.authorize.assert_not_called()
    assert [p async for p in c.speak(new[0])] == [AUDIBLE]
    c.playout.authorize.assert_called_once()
    await drain(c)


@pytest.mark.parametrize("interrupted", [True, False])
async def test_memory_accepts_only_one_complete_current_response(agent, interrupted):
    c = agent
    question = "Where is the east entrance?"
    for _ in range(2):
        c.clear()
        c.select(question)
        c.confirm()
        piece, = [s async for s in c.reply(question)]
        c.remember(piece, False, generation=piece.generation)
        assert all(m["role"] == "user" for m in c.history)
        assert [p async for p in c.speak(piece)] == [AUDIBLE]
        await drain(c)
        if len(c.history) == 1:
            old = piece
    assert piece == old
    c.remember(old, False, generation=old.generation)
    c.remember(piece, False)
    c.remember("An unrelated answer.", False, generation=piece.generation)
    assert all(m["role"] == "user" for m in c.history)
    c.remember(piece, interrupted, generation=piece.generation)
    c.remember(piece, False, generation=piece.generation)
    assistant = [m["content"] for m in c.history if m["role"] == "assistant"]
    assert assistant == ([] if interrupted else [piece])
    commits = [a for a in c.trace.log.call_args_list if a.args[0] == "history_committed"]
    assert len(commits) == int(not interrupted)
    assert all(a.kwargs == {"phrases": 1} for a in commits)
    skips = [a for a in c.trace.log.call_args_list if a.args[0] == "history_skipped"]
    assert all("text" not in a.kwargs for a in skips)
    assert any(a.kwargs["reason"] == "interrupted" for a in skips) == interrupted


async def test_abandoned_synthesis_never_commits_the_unsent_remainder(agent):
    c = agent
    question = "Which entrance is open?"
    c.select(question)
    c.confirm()
    piece, = [s async for s in c.reply(question)]
    stream = c.speak(piece)
    assert await anext(stream) == AUDIBLE
    await stream.aclose()
    c.remember(piece, False, generation=piece.generation)
    assert c.history == [{"role": "user", "content": question}]
    await drain(c)


async def test_stale_audio_wait_cannot_reopen_blocked_playout(agent):
    c = agent
    started = asyncio.Event()

    async def blocked(text):
        started.set()
        await asyncio.Event().wait()
        yield AUDIBLE

    c.speech.chunks = blocked
    c.playout = MagicMock()
    question = "Which entrance is open?"
    c.select(question)
    c.confirm()
    piece, = [s async for s in c.reply(question)]
    await started.wait()
    waiting = asyncio.create_task(anext(c.speak(piece), None))
    await asyncio.sleep(0)
    c._start(2)
    assert await asyncio.wait_for(waiting, 1) is None
    c.playout.authorize.assert_not_called()
    c.playout.interrupt.assert_called_once()
    await drain(c)


@pytest.mark.parametrize("resolve,allow,expected",[(False,True,False),(True,False,False),(True,True,True)])
async def test_optional_dispute_only_uses_selected_answer_profile(agent,resolve,allow,expected):
    from workers.answer import instructions
    from workers.tiers import PROFILES
    c=agent
    c.notes="Juniper meets in the library. Jupiter meets in the garden."
    c.prompt=instructions(c.notes)
    c.resolve_disputes=resolve
    calls=[]
    f=c.llm.request
    def tracked(body,*,before_send):
        calls.append(body)
        return f(body,before_send=before_send)
    c.llm.request=tracked
    question="Where does Juniper meet today?"
    c.planner.evidence.observe("Where does Jupiter meet today?", "local")
    c.propose(question,"primary",eager=True)
    await drain(c)
    c.select(question)
    assert c.selected.request != question.rstrip("?")
    if resolve:
        assert c.selected.writer is None
        assert not [a for a in calls if a["max_output_tokens"]!=16]
    if allow:
        c.confirm()
        await drain(c)
    else:
        c.clear()
    answers=[a for a in calls if a["max_output_tokens"]!=16]
    assert len(answers)==int(allow)
    if allow:
        b=answers[0]
        assert (b["model"],b["service_tier"])==PROFILES["sol-fast" if expected else c.profile]
        assert b["input"][0]["content"]==instructions(c.notes,disputed=expected)
        assert b["input"][-1]["content"]==("Where does [juniper | jupiter] meet today" if expected else c.selected.request)
        assert c.history[-1]["content"]==c.selected.request
        assert c.final.text==question
    await drain(c)



@pytest.mark.parametrize("quiet", [720, 900, 990])
async def test_unknown_opening_cannot_bypass_conditional_hold(agent, quiet):
    c = agent
    gate = asyncio.Event()

    async def late(*args, **kwargs):
        await gate.wait()
        yield {"type": "response.output_text.delta", "delta": "Refunds are allowed only on weekdays."}
        yield {"type": "response.completed", "response": {}}

    c.llm.request = late
    c.select("Are refunds available?")
    c.floor.quiet = quiet
    try:
        assert not c._can_commit()
        assert c.permission and not c.final
    finally:
        gate.set()
        await drain(c)
    assert not c._can_commit()
    assert c._start(2) is False
    assert not c.history and not c.audio


@pytest.mark.parametrize("opening", ["", "The voucher is valid only at weekends."])
async def test_safety_hold_closes_on_stalled_microphone(agent, opening):
    c = agent
    c.select("Is the voucher valid?")
    c.selected.opening = opening
    c.floor.quiet = 810
    c.selected_at -= 3
    assert not c._can_commit()
    assert c.selected is None and not c.history
    await drain(c)


async def test_late_plain_answer_needs_no_extra_hold(agent):
    c = agent
    c.select("Where is the exit?")
    c.floor.quiet = 800
    assert not c._can_commit()
    await drain(c)
    assert c.selected.opening and c._can_commit()



async def test_no_opening_after_full_quiet_or_failed_writer_can_finish(agent):
    c = agent
    c.select("Is a pass required?")
    c.floor.quiet = 1000
    assert c._can_commit()
    c.floor.quiet = 800
    c.selected.error = RuntimeError("no answer")
    assert c._can_commit()
    c.clear()
    await drain(c)



@pytest.mark.parametrize("message,send_after", [("Update", 220), ("EagerEndOfTurn", 140)])
async def test_manual_endpoint_anticipation_requires_primary_eager_event(agent, message, send_after):
    c = agent
    stream = c.events()
    c.input.event("StartOfTurn")
    assert await anext(stream) == ("start", "")
    c.input.event(message,"Where is the north entrance?", end_of_turn_confidence=0.65,
                  audio_window_end=0.18)
    pending = asyncio.create_task(anext(stream))
    try:
        async with asyncio.timeout(1):
            while not c.words:
                await asyncio.sleep(0)
        await c.send(AUDIBLE[:320] * 10 + SILENCE * (send_after // 10 - 2))
        assert not c.input.forced
        await c.send(SILENCE * 2)
        assert c.input.forced == [1]
    finally:
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
        await stream.aclose()
        c.clear()
        await drain(c)


async def test_resumption_removes_early_manual_end_authority(agent):
    c = agent
    stream = c.events()
    c.input.event("StartOfTurn")
    assert await anext(stream) == ("start", "")
    c.input.event("EagerEndOfTurn","When does the canopy open?", end_of_turn_confidence=0.64,
                  audio_window_end=0.16)
    c.input.event("TurnResumed","When does the canopy open for visitors?",
                  end_of_turn_confidence=0.64,audio_window_end=0.20)
    pending = asyncio.create_task(anext(stream))
    try:
        async with asyncio.timeout(1):
            while c.input.inbox.qsize():
                await asyncio.sleep(0)
        await c.send(AUDIBLE[:320] * 10 + SILENCE * 18)
        assert not c.input.forced
        await c.send(AUDIBLE[:320] * 12 + SILENCE * 36)
        assert not c.input.forced
    finally:
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
        await stream.aclose()
        c.clear()
        await drain(c)


@pytest.mark.parametrize("short",["Wait!", "Stop.", "No.", "Please hold on."])
async def test_explicit_stop_retires_stale_response_and_preserves_next_request(agent,short):
    from workers.spoken_controls import Controls

    c = agent
    c.controls = Controls(None)
    c.playout = MagicMock()
    c.select("Where is the entrance?")
    c.confirm()
    await drain(c)
    c.delivered = True
    stream = c.events()
    c.input.event("StartOfTurn",short,turn=2)
    c.input.event("EndOfTurn",short,turn=2)
    assert await anext(stream)==("start","")
    assert await asyncio.wait_for(anext(stream), 1)==("end","")
    assert c.final is None and not c.drafts
    c.playout.interrupt.assert_called_once()
    assert c.history==[dict(role="user",content="Where is the entrance?")]
    c.input.event("StartOfTurn","Which door",turn=3)
    c.input.event("EndOfTurn","Which door is east?",turn=3)
    assert await anext(stream)==("start","")
    await c.send(SILENCE*115)
    assert await asyncio.wait_for(anext(stream),1)==("end","Which door is east?")
    assert c.final and not c.barged
    await stream.aclose()
    await drain(c)

@pytest.mark.parametrize("transcript",["Whale.", "Wait, which way is east?"])
async def test_acoustic_stop_without_primary_and_late_misrecognition(agent,transcript):
    from workers.spoken_controls import Controls

    c=agent
    c.controls=Controls(None,lambda *a:True)
    c.playout=MagicMock()
    c.select("Which door is open?")
    c.confirm()
    await drain(c)
    c.delivered = True
    stream=c.events()
    await c.send(SILENCE*30)
    await c.send(AUDIBLE*32)
    await c.send(SILENCE*20)
    if c.controls.task:
        await c.controls.task
    await c.send(SILENCE*2)
    assert await asyncio.wait_for(anext(stream),1)==("start","")
    assert await asyncio.wait_for(anext(stream),1)==("end","")
    assert c.final is None and not c.drafts
    c.playout.interrupt.assert_called_once()
    c.input.event("StartOfTurn",transcript,turn=2)
    c.input.event("EndOfTurn",transcript,turn=2)
    assert await anext(stream)==("start","")
    await c.send(SILENCE*110)
    want="" if len(transcript.split())==1 else transcript
    assert await asyncio.wait_for(anext(stream),1)==("end",want)
    assert bool(c.final)==bool(want)
    await stream.aclose()
    await drain(c)
    await c.controls.close()



@pytest.mark.parametrize("unheard", ["", "   ", None, "...", "?!"])
async def test_empty_continuation_cannot_restore_superseded_question(agent, unheard):
    c = agent
    turns = c.events()
    original = "Which door is east?"
    c.input.event("StartOfTurn", turn=1)
    assert await anext(turns) == ("start", "")
    # Only one open SDK turn across this split. The primary signaled
    # more speech but could not transcribe it, even with a long pause.
    c.input.event("EndOfTurn", original, turn=1, audio_window_end=1)
    c.input.event("StartOfTurn", turn=2)
    c.input.event("Update", "No", turn=2, audio_window_end=1.5)
    c.input.event("EndOfTurn", unheard, turn=2, audio_window_end=1.6)
    c.floor.total, c.floor.quiet = 4000, 2400
    assert await asyncio.wait_for(anext(turns), 1) == ("end", "")
    await drain(c)
    assert c.finished == 2 and not c.history and not c.carry
    assert c.selected is c.final is None and not c.permission
    assert not c.audio and not c.drafts
    c.input.event("StartOfTurn", turn=3)
    assert await anext(turns) == ("start", "")
    c.input.event("EndOfTurn", "Which door is west?", turn=3, audio_window_end=4)
    assert await asyncio.wait_for(anext(turns), 1) == ("end", "Which door is west?")
    assert c.history == [{"role": "user", "content": "Which door is west?"}]
    await turns.aclose()


async def test_nonempty_continuation_still_replaces_provisional_turn(agent):
    c = agent
    turns = c.events()
    c.input.event("StartOfTurn")
    assert await anext(turns) == ("start", "")
    c.input.event("EndOfTurn", "Which door is east?", audio_window_end=1)
    c.input.event("StartOfTurn", turn=2)
    c.input.event("EndOfTurn", "I mean west.", turn=2, audio_window_end=2)
    c.floor.total, c.floor.quiet = 4000, 2000
    full = "Which door is east? I mean west."
    assert await asyncio.wait_for(anext(turns), 1) == ("end", full)
    assert c.history == [{"role": "user", "content": full}]
    await turns.aclose()
