"""One isolated clarification after a definitively abandoned acoustic endpoint."""

import asyncio
import re
import time
from contextlib import aclosing

from control.admission import optional_work
from workers.response_text import ResponseText
from workers.tiers import charge, request_body
from workers.turn_policy import Floor
from workers.voice_streams import ProviderFault

_INSTRUCTION = """A caller continued speaking but the last part was inaudible.
Ask them directly to repeat what was missed. Write only one short, polite English
question of at most twelve words. Use a modal question addressed to the caller.
No answer, guesses, topic, names, numbers, preamble, or commentary."""

# Check the entire generated utterance before synthesis. Only conversational
# words referring to the unheard speech are safe. There is no substitute text.
_NEUTRAL = frozenset("""
again bit end few it just last of part phrase please portion question request said
that the what word words you your
""".split())
_VERB = re.compile(r"(?:can|could|would|will) you (?:please )?"
                   r"(?:mind )?(repeat|repeating|restate|restating|say|saying) (.+)\?")


def repeat_question(text):
    # Permit one comma before a final courtesy word, without altering what is spoken.
    text = re.sub(r",(?= please\?$)", "", text, flags=re.I)
    if not re.fullmatch(r"[A-Za-z]+(?: [A-Za-z]+){3,11}\?", text):
        return False
    match = _VERB.fullmatch(text.lower())
    if not match:
        return False
    verb, obj = match.groups()
    # Only the assistant missed speech. Never ask the caller to repeat
    # the assistant's own words or assume that the caller heard poorly.
    words = set(re.sub(r"\bi missed\b", "", obj).split())
    return bool(
        words <= _NEUTRAL
        and words & {"that", "it", "bit", "end", "part", "phrase", "portion", "question",
                     "request", "word", "words", "what"}
        and (not verb.startswith("say") or "again" in words)
    )


def pending_sound(agent):
    # Check both half-blocks and a burst of quiet 10 ms frames. Do not
    # advance the acoustic clock. An incomplete frame remains a veto.
    if not agent.mic:
        return False
    if len(agent.mic) % 320 or len(agent.mic) > 320 * 50:
        return True
    samples = memoryview(agent.mic).cast("h")
    return any(not Floor.certainly_quiet(samples[i:i + 160]) for i in range(0, len(samples), 160))


class Missed:
    """Single-use handoff to the SDK reader, never a transcript or answer."""

    def __init__(self, agent, sink):
        self.agent = agent
        self.sink = sink
        self.output_generation = sink.generation
        self.epoch = agent.epoch
        self.created = time.monotonic()
        self.task = None
        self.stage = "handoff"
        self.skipped = None

    def _blocker(self):
        a = self.agent
        if (a._missed is not self or self.epoch != a.epoch
                or (self.task and self.task.cancelling()) or a.trace.ended is True):
            return "retired"
        if a.active or a.selected or a.final or a.permission or a.delivered:
            return "replaced"
        if a.floor.resumed or a.floor.quiet < 1000 or pending_sound(a):
            return "sound"
        if time.monotonic() - a._mic_at > 0.25:
            return "mic_stopped"
        if a.packet_window:
            if a.packet_window.blocked:
                return "mic_backlog"
            if a.packet_window.pending > max(len(a.mic) // 2, a.packet_window.quiet_tail):
                return "pending_pcm"
        if a.input.recovery_blocked():
            return "recognition"
        if a.controls and (a.controls.detected or a.controls.pending(a.floor)):
            return "control"
        if (a.playout is None or not a.playout.blocked
                or a.playout.missed_sink() is not self.sink or not self.sink.blocked
                or self.output_generation != self.sink.generation):
            return "output_changed"
        return None

    def live(self):
        return self._blocker() is None

    def _close(self):
        a = self.agent
        if a._missed is self:
            a._missed = None
            # A stop may reach primary recognition after acoustic cancellation.
            # Allow up to 1.5 s of input for the next primary onset.
            a._missed_control_until = a.floor.total + 1500

    def _skip(self, reason):
        # A terminal receipt acknowledges a provider operation, not permission
        # to speak. Report the stage without recording rejected model output.
        if self.skipped is None:
            if reason in ("revoked", "no_longer_live", "no_audio", "no_playout"):
                reason = self._blocker() or reason
            self.skipped = reason
            self.agent.trace.log(
                "missed_question_skipped", reason=reason, stage=self.stage, epoch=self.epoch
            )

    def cancel(self, reason="revoked"):
        if self.agent._missed is not self:
            return
        self._skip(reason)
        self._close()
        if self.task:
            self.task.cancel()
            if self.output_generation == self.sink.generation:
                # Revoke synchronously, before another generation can be
                # authorized while the native capture callback is outstanding.
                self.sink.clear()

    def start(self):
        if self.task:
            return
        if not self.live() or time.monotonic() - self.created > 0.25:
            self.cancel()
            return
        self.task = self.agent.launch(self._run())

    async def _question(self):
        a = self.agent
        body = request_body(a.profile, [
            {"role": "system", "content": _INSTRUCTION},
            {"role": "user", "content": '{"audio":"unheard_tail"}'},
        ], 40)
        origin = dict(origin_turn=a.trace.turn, origin_attempt=a.trace.attempt)

        def usage(**fields):
            a.trace.log("usage", clarification=True, **origin, **fields)

        def before_send():
            if not self.live() or not a.speech.spare() or len(a.llm.pending) >= a.llm.capacity - 1:
                raise ProviderFault("clarification unavailable")
            receipt = charge(a.meter, body, usage)
            a.trace.log("missed_question_request", epoch=self.epoch)
            return receipt

        text = ""
        proof = ResponseText(body["model"])
        async with aclosing(a.llm.request(body, before_send=before_send)) as stream:
            async for event in stream:
                if not self.live():
                    self._skip("no_longer_live")
                    return
                proof.observe(event)
                if event["type"] == "response.output_text.delta":
                    text += event["delta"]
                    if len(text) > 100:
                        self._skip("question_too_long")
                        return
                elif event["type"] == "response.completed":
                    if event["response"].get("status") != "completed":
                        self._skip("incomplete")
                        return
                    if not repeat_question(text.strip()):
                        self._skip("rejected_question")
                        return
                    return text.strip()

    async def _audio(self, text):
        data = bytearray()
        async with aclosing(self.agent.speech.chunks(text, live=self.live)) as stream:
            async for block in stream:
                if not self.live() or len(block) % 2 or len(data) + len(block) > 5 * 48000:
                    return
                data.extend(block)
        samples = memoryview(data).cast("h")
        if len(samples) < 4800:
            return
        # Suppress click-only responses. Require at least ten distinct
        # 10 ms frames with meaningful signal, ignoring a constant offset.
        audible = 0
        for offset in range(0, len(samples) - 239, 240):
            frame = samples[offset : offset + 240]
            if max(frame) - min(frame) > 800:
                audible += 1
                if audible >= 10:
                    return data

    async def _run(self):
        a = self.agent
        optional_work.set(True)
        try:
            async with asyncio.timeout(3):
                if not self.live():
                    self._skip("no_longer_live")
                    return
                self.stage = "text"
                question = await self._question()
                if not question or not self.live():
                    self._skip("no_longer_live" if question else "no_question")
                    return
                self.stage = "speech"
                audio = await self._audio(question)
            if audio and self.live():
                self.stage = "playout"
                a.trace.log("missed_question_ready", text=question, epoch=self.epoch)
                async with asyncio.timeout(6):
                    if await a.playout.play_missed(audio, self.live):
                        a.trace.log("missed_question_sent", text=question, epoch=self.epoch)
                    else:
                        self._skip("no_playout")
            else:
                self._skip("no_longer_live" if audio else "no_audio")
        except asyncio.CancelledError:
            self._skip("cancelled")
            raise
        except Exception as exc:
            # This optional work cannot fail the call, reopen a lane or retry.
            a.trace.log("missed_question_failed", kind=type(exc).__name__, epoch=self.epoch)
        finally:
            self._close()
