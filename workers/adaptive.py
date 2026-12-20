"""Bounded, speculative cloud turns. Only the confirmed user message unlocks speech."""

import asyncio
import random
import re
import time
import uuid
from collections import deque
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass, field

import aiohttp

from control.admission import RecordedMeter, optional_work
from workers import evidence
from workers.answer import DISPUTE_PROFILE, INTENT, boundary, disputed_word, reversal_risk
from workers.clarification import response_instructions
from workers.cloud import LEDGER, PAUSE, Segments
from workers.common import ADAPTIVE_STRATEGIES, HYBRID_STRATEGIES
from workers.end_guard import defer_force
from workers.history_gap import context
from workers.join_previews import JoinedPlanner
from workers.joint_hearing import second_gap
from workers.missed import Missed
from workers.packet_window import PacketWindow
from workers.phonetics import NoteSounds
from workers.phrase_delivery import PhraseAudio
from workers.playout import NativeReceipt, protect_playout
from workers.response_text import ResponseText
from workers.spoken_controls import Controls, control, spotter
from workers.tiers import DEFAULT, PROFILES, charge, request_body
from workers.turn_policy import Floor, Planner, completion, identity, pause, tokens
from workers.vocabulary import VOCABULARY_STRATEGIES
from workers.voice_input import Flux, Input, Transcription, auth
from workers.voice_output import Flash, RealtimeSpeech
from workers.voice_recovery import delivery
from workers.voice_streams import Channel, NotAdmitted, ProviderFault
from workers.worded import Worded


def backchannel(text):
    """Narrow English acknowledgment class. Do not absorb a question."""
    token = "".join(tokens(text)).replace("-", "").replace("‑", "")
    return bool(
        not text.rstrip().endswith("?")
        and re.fullmatch(r"(?:m{1,4}hm{1,4}|uhhuh|m{2,4}|hm{2,3})", token)
    )


class RejectedPlan(ProviderFault):
    """The provider finished normally but the private reply failed local validation."""


class Released(str):
    """A phrase and its confirmed response, kept separate from the spoken words."""

    def __new__(cls, text, generation):
        phrase = super().__new__(cls, text)
        phrase.generation = generation
        return phrase


@dataclass(eq=False)
class Draft:
    text: str
    request: str
    phrases: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(34))
    allowed: deque = field(default_factory=deque)
    opening: str = ""
    error: Exception | None = None
    intent: asyncio.Task | None = None
    writer: asyncio.Task | None = None
    generation: str | None = None
    released: list[str] = field(default_factory=list)
    voiced: int = 0
    complete: bool = False
    memory_closed: bool = False
    receipt: NativeReceipt | None = None
    claimed: bool = False
    has_token: bool = False
    sensitive: bool = False
    joined: bool = False
    worded: bool = False
    confirmed: asyncio.Event = field(default_factory=asyncio.Event)
    dispute: str | None = None
    joint_hearing: bool = False
    check_sources: bool = False


@dataclass
class Audio:
    error: Exception | None = None
    chunks: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(66))
    ready: bool = False
    contested: bool = False
    received_partial: bool = False
    onset: bytes = b""
    first: float = 0
    writer: asyncio.Task | None = None


class Adaptive:
    segments = Segments
    packet_window = None
    complete_voice = False
    worded = False
    _missed = None
    _mic_at = 0.0
    _resumptions = 0
    _missed_control_until = -1
    # Leave headroom in the existing 1.5 s pre-output recovery window.
    stall_delay = 1.25

    def __init__(self, session, trace, spec, meter):
        self.trace, self.meter = trace, meter
        self.profile = spec.get("answer_profile", DEFAULT)
        self.model, self.tier = PROFILES[self.profile]
        self.notes = spec.get("notes", "")
        self.threshold = PAUSE[spec["eagerness"]]
        self.strategy = spec["cloud_strategy"]
        vocabulary = spec.get("vocabulary")
        if vocabulary is not None and self.strategy not in VOCABULARY_STRATEGIES:
            raise ValueError("Vocabulary requires a primary adaptive Flux stream")
        self.control = self.strategy == "openai"
        experiment = spec.get("experiment", {})
        self.clarify_missed = experiment.get("clarify_missed", False)
        if type(self.clarify_missed) is not bool or (
            self.clarify_missed and self.strategy not in {"adaptive", "assisted"}
        ):
            raise ValueError("Missed speech clarification requires adaptive or assisted Flash speech")
        self.verify_missed = experiment.get("verify_missed", False)
        if type(self.verify_missed) is not bool or (self.verify_missed and not self.clarify_missed):
            raise ValueError("Source checks require missed speech clarification")
        self.recover_speech = experiment.get("recover_speech", False)
        if type(self.recover_speech) is not bool or (
            self.recover_speech and self.strategy not in {"assisted", "adaptive"}
        ):
            raise ValueError("Voice recovery requires adaptive or assisted Flash speech")
        self.guard_last_word = experiment.get("guard_last_word", False)
        if type(self.guard_last_word) is not bool or (
            self.guard_last_word and self.strategy not in VOCABULARY_STRATEGIES
        ):
            raise ValueError("The last-word guard requires an adaptive Flux stream")
        self.clarify_ambiguity = experiment.get("clarify_ambiguity", False)
        if type(self.clarify_ambiguity) is not bool or (
            self.clarify_ambiguity and self.strategy not in ADAPTIVE_STRATEGIES
        ):
            raise ValueError("Invalid ambiguity policy")
        self.direct_values = experiment.get("direct_values", False)
        if type(self.direct_values) is not bool or (
            self.direct_values and self.strategy not in VOCABULARY_STRATEGIES
        ):
            raise ValueError("Direct values require a primary adaptive Flux stream")
        self.complete_voice = experiment.get("complete_voice", False)
        if type(self.complete_voice) is not bool or (
            self.complete_voice and self.strategy not in {"assisted", "adaptive"}
        ):
            raise ValueError("Complete phrase delivery requires adaptive or assisted Flash speech")
        self.prompt = response_instructions(
            self.notes, clarify=self.clarify_ambiguity, direct_values=self.direct_values
        )
        self.resolve_disputes = experiment.get("resolve_disputes", False)
        if type(self.resolve_disputes) is not bool or (
            self.resolve_disputes and self.strategy not in VOCABULARY_STRATEGIES
        ):
            raise ValueError("Dispute resolution requires a primary adaptive Flux stream")
        self.note_sounds = NoteSounds(self.notes) if self.resolve_disputes else None
        spoken = experiment.get("spoken_controls", False)
        if type(spoken) is not bool or (spoken and self.strategy not in VOCABULARY_STRATEGIES):
            raise ValueError("Spoken controls require a primary adaptive Flux stream")
        self.controls = Controls(spotter()) if spoken else None
        self.barged = self.answering = False
        self.join_previews = experiment.get("join_previews", False)
        if type(self.join_previews) is not bool or (
            self.join_previews and self.strategy not in {"assisted", "local-voice"}
        ):
            raise ValueError("Joining previews requires a primary and a local recognizer")
        self.worded = experiment.get("worded", False)
        if type(self.worded) is not bool or (
            self.worded and (
                self.strategy != "assisted" or self.join_previews or self.resolve_disputes
                or self.verify_missed
            )
        ):
            raise ValueError("Private spelling requires the ordinary assisted planner")
        self.native_end = experiment.get("native_end", False)
        self.confirmed_only = experiment.get("confirmed_only", False)
        self.text_only = self.confirmed_only or experiment.get("text_only", False)
        self.max_drafts = experiment.get("max_drafts") or 8
        if self.strategy in {"assisted", "local-voice"}:
            from workers.assisted import Assisted

            self.input = Assisted(
                session, trace, meter, preview_asr=spec.get("preview_asr"), vocabulary=vocabulary
            )
            if self.strategy == "local-voice":
                from workers.hybrid import HybridSpeech

                self.speech = HybridSpeech(self.input, standalone=True)
            else:
                self.speech = Flash(session, trace, meter)
        elif self.strategy in HYBRID_STRATEGIES:
            from workers.hybrid import HybridInput, HybridSpeech

            self.input = HybridInput(session, trace, meter, strategy=self.strategy)
            self.speech = HybridSpeech(self.input)
        else:
            self.input = (
                Transcription(session, trace, meter)
                if self.control
                else Flux(session, trace, meter, vocabulary=vocabulary)
            )
            self.speech = (RealtimeSpeech if self.control else Flash)(session, trace, meter)
        self.stt_model = self.input.model
        self.tts_model, self.voice = self.speech.model, self.speech.voice
        self.llm = Channel(session, "openai", "wss://api.openai.com/v1/responses", auth())
        self.llm.admission = getattr(meter, "admission", None)
        if isinstance(self.speech, Flash):
            self.speech.channel.admission = self.llm.admission
        self.history = []
        self._gap_before = None
        self.tasks = set()
        self.floor = Floor()
        self.mic = bytearray()
        if spec.get("worker") == "livekit" and spec.get("pcm"):
            self.packet_window = PacketWindow(trace, check_quiet=self.clarify_missed)
        self.drafts = {}
        self.audio = {}
        self.turn = None
        self.finished = -1
        self.playout = None
        self.interjection = None
        self.epoch = 0
        self._stall_timer = None
        self.clear()
        self.input.on_failure = self._recognition_failed

    def _recognition_failed(self):
        # The SDK can still be handling the last final, with a ready
        # response waiting for release. Revoke it before the next read.
        was_final = self.final is not None
        self.clear()
        if was_final and self.playout:
            self.playout.interrupt()

    def launch(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    def _launch_writer(self, coro, owner, queue):
        def interrupted(task):
            # A coroutine canceled before it starts never reaches its finally
            # block. Wake any SDK consumer already waiting on its queue.
            if task.cancelled() and owner.error is None:
                owner.error = ProviderFault("writer interrupted")
                if not queue.full():
                    queue.put_nowait(None if isinstance(owner, Draft) else owner.error)

        owner.writer = self.launch(coro)
        owner.writer.add_done_callback(interrupted)

    def _write_answer(self, draft):
        self._launch_writer(self.generate(draft, self.previous_messages()), draft, draft.phrases)

    def clear(self, *, split=False):
        if self._missed:
            self._missed.cancel()
        if self._stall_timer is not None:
            self._stall_timer.cancel()
            self._stall_timer = None
        self.epoch += 1
        self._admitted = set()
        for draft in self.drafts.values():
            if not draft.phrases.full():
                draft.phrases.put_nowait(None)
        for audio in self.audio.values():
            if not audio.chunks.full():
                audio.chunks.put_nowait(None)
        for task in self.tasks:
            task.cancel()
        self.drafts = {}
        self.audio = {}
        if split:
            self.planner.resume(split=True, prefix=self.carry)
        else:
            planner = Worded if self.worded else JoinedPlanner if self.join_previews else Planner
            self.planner = planner(
                max_drafts=self.max_drafts,
                max_speech=1,
                coordinate=self.strategy in {"assisted", "local-voice"},
                note_sounds=self.note_sounds,
            )
            self.intent_count = 0
            self.recovered = False
            self.delivered = False
            self.carry = ""
            self._split_from = None
        self._segment_end = None
        self.selected = self.final = None
        self.permission = False
        self.selected_at = 0
        self.active = self.forced = self.eager = self._eager_event = False
        self._missed_control_active = False
        self.words = 0
        self.decoded_ms = None
        self.current_text = ""
        self.current_confidence = 0.0
        self.current_scores = ()
        self._guard_covered_ms = None
        self._guard_logged = False
        self.floor.mark()

    @property
    def generation(self):
        return self.final.generation if self.final else None

    def _mark_gap(self):
        if self.clarify_missed:
            # An earlier value can still be useful for an explicitly historical
            # question. Store just the location of the most recent gap.
            self._gap_before = len(self.history)
            self.trace.log("history_gap", messages=self._gap_before)

    def previous_messages(self):
        return context(self.history, self._gap_before)

    def _append_history(self, role, content):
        self.history.append(dict(role=role, content=content))
        dropped = max(0, len(self.history) - 24)
        if dropped:
            self.history = self.history[dropped:]
            if self._gap_before is not None:
                self._gap_before -= dropped
                if self._gap_before < 0:
                    self._gap_before = None

    def remember(self, text, interrupted, *, generation=None):
        # An SDK can report an earlier answer after the next one is already
        # speaking. Also reject partial output and generated but unsent text.
        draft = self.final
        if generation and generation == self.generation and interrupted and draft.receipt:
            # A later interruption can still revoke a pending native drain.
            draft.receipt.failed = True
        if not generation or generation != self.generation or draft.memory_closed:
            self.trace.log("history_skipped", reason="closed_or_stale")
            return
        if interrupted:
            draft.memory_closed = True
            self.trace.log("history_skipped", reason="interrupted")
            return
        if (
            not draft.complete
            or not draft.voiced
            or draft.voiced != len(draft.released)
            or not text
            or text.split() != " ".join(draft.released).split()
        ):
            self.trace.log(
                "history_skipped",
                reason="incomplete_or_changed",
                released=len(draft.released),
                voiced=draft.voiced,
            )
            return
        draft.memory_closed = True
        if draft.receipt and draft.receipt.matches() and draft.receipt.pending() is True:
            # Pipecat can report complete text with audio still in the native queue.
            self.launch(self._drain_history(draft, text))
            return
        self._commit_history(draft, text)

    async def _drain_history(self, draft, text):
        try:
            async with asyncio.timeout(1):
                await draft.receipt.source.wait_for_playout()
        except Exception:
            draft.receipt.failed = True
        self._commit_history(draft, text)

    def _commit_history(self, draft, text):
        if draft.receipt and (
            draft is not self.final or self.trace.ended is True
            or not draft.receipt.matches() or draft.receipt.pending() is True
        ):
            self.trace.log("history_skipped", reason="native_output")
            return
        self._append_history("assistant", text)
        accepted = {"native_samples": draft.receipt.taken // 2} if draft.receipt else {}
        self.trace.log("history_committed", phrases=draft.voiced, **accepted)

    def recover(self, error, *, voice=False):
        """One fresh attempt for a confirmed failure, before the first sample.

        This is a bounded conversational recovery, never a latency reset.
        Keep reservations for uncertain previous requests. Require headroom
        on both services before starting more work.
        """
        if isinstance(error, NotAdmitted):
            # A rejected private reservation was never charged or sent. Only
            # the selected draft gets to use the reserved confirmed capacity.
            if self.selected is not None and not self.floor.resumed and not self.delivered:
                self.trace.log("confirmed_admission", stage="voice" if voice else "text")
                return True
            return False
        if (
            not isinstance(error, ProviderFault)
            or not error.retryable
            or self.recovered
            or self.delivered
            or self.floor.resumed
            or self.selected is None
            or time.monotonic() - self.selected_at > 1.5
            or len(self.llm.pending) >= self.llm.capacity - 1
            or not self.speech.spare()
        ):
            return False
        self.recovered = True
        self.trace.log("speech_retry" if voice else "draft_retry")
        return True

    def _begin(self, text, request):
        draft = self.drafts.get(request)
        if draft is None:
            draft = self.drafts[request] = Draft(text, request)
            draft.check_sources = self.verify_missed and self._gap_before is not None
            if self.resolve_disputes:
                draft.dispute = disputed_word(self.notes, identity(text), request)
                if draft.dispute is None and self.clarify_ambiguity:
                    draft.dispute = second_gap(self.note_sounds, self.notes, identity(text), request)
                    draft.joint_hearing = draft.dispute is not None
            # The higher-cost route must wait for selection and explicit
            # permission. A superseded early hypothesis never gets billed.
            if not self.confirmed_only and draft.dispute is None and not draft.check_sources:
                self._write_answer(draft)
        return draft

    def _retire_waiting(self):
        """Retire only unsupported private work still waiting to reserve credit."""
        if self.selected or not self.active:
            return

        def waiting(task):
            return task is not None and not task.done() and task not in self._admitted

        retained = set(self.planner.latest.values())
        for key, draft in reversed(tuple(self.drafts.items())):
            if key in retained:
                continue
            if waiting(draft.intent):
                draft.intent.cancel()
                draft.intent = None
                self.intent_count -= 1
            if waiting(draft.writer):
                draft.writer.cancel()
                self.planner.refused(key)
                del self.drafts[key]
        if isinstance(self.speech, Flash):
            openings = {d.opening for k, d in self.drafts.items() if k in retained}
            for text, audio in tuple(self.audio.items()):
                if text not in openings and waiting(audio.writer):
                    audio.writer.cancel()
                    del self.audio[text]
                    self.planner.syntheses -= 1

    def propose(self, text, source, *, confidence=0.0, eager=False, scores=()):
        if self.selected or len(text) > 4096:
            return
        if source == "local" and self.current_text:
            # Local VAD may have cut away the first sentence. Never treat a
            # shorter suffix as if it described the entire request.
            earlier, candidate = tokens(self.current_text), tokens(text)
            if candidate and earlier and earlier[0] != candidate[0] and len(candidate) < len(earlier):
                parts = self.current_text.split()
                anchors = [
                    i
                    for i in range(1, len(earlier) - 1)
                    if earlier[i : i + 2] == candidate[:2] and parts[i - 1].endswith((".", "?", "!"))
                ]
                if len(anchors) == 1:
                    text = " ".join((*parts[: anchors[0]], text))
                else:
                    return
        if self._missed_control_active and control(text):
            return
        if self.barged and control(text, answering=self.answering):
            # A later phrase may turn a short instruction into a request.
            return
        segment = len(text.split())
        if self.carry:
            text, scores = self.carry + " " + text, ()
        proposal = self.planner.observe(
            text,
            source,
            time.monotonic(),
            eager=eager,
            confidence=confidence,
            quiet=self.floor.quiet,
            scores=scores,
            segment=segment,
        )
        if not proposal:
            return
        request, voice = proposal
        if request not in self.drafts and len(self.llm.pending) >= 4:
            # The planner records an attempt optimistically. A lane refused
            # before submission must not consume a scarce remaining draft.
            self.planner.refused(request)
            self.trace.log("draft_skipped", reason="capacity")
            return
        if self.worded and self.planner.candidate == request:
            # This text is only a prediction of future primary formatting.
            # It does not update recognition, intent, or permission to speak.
            self.trace.log("private_spelling", observed=text, request=request)
            tentative = self._begin(request, request)
            tentative.worded = True
            return
        if self.join_previews and self.planner.extended_request == request:
            self.trace.log("joined_preview", request=request)
            tentative = self._begin(request, request)
            tentative.joined = True
            return
        draft = self._begin(text, request)
        if (
            voice
            and source in {"primary", "partial", "local"}
            and draft.intent is None
            and self.intent_count < 2
            and completion(text) == "ambiguous"
            and len(text.split()) >= 3
            and (confidence >= 0.08 or self.floor.quiet >= 40 or text.endswith(("?", ".", "!")))
        ):
            draft.intent = self.launch(self.is_direct(text))
            self.intent_count += 1
        if voice and draft.opening:
            self._prepare_audio(draft)

    def select(self, text, scores=()):
        """A primary endpoint is still provisional during the acoustic hold."""
        request = self.planner.final(text, scores)
        self.selected_at = time.monotonic()
        draft = self.selected = self._begin(text, request)
        if not draft.has_token and self.recover(draft.error):
            # A speculative failure can precede selection. Reopen neither its
            # channel nor its terminal queue for the replacement.
            del self.drafts[request]
            draft = self.selected = self._begin(text, request)
        draft.text = text
        if draft.worded:
            self.trace.log("spelling_selected", request=request, has_token=draft.has_token)
        self.trace.log(
            "selection",
            text=text,
            quiet_ms=self.floor.quiet,
            hint=request != identity(text),
            drafts=self.planner.spent,
            received_ms=self.floor.total,
            covered_ms=self.decoded_ms,
            restart_ms=self.floor.last_restart,
            resumed=self.floor.resumed,
        )
        for other in self.drafts.values():
            if other is not draft and other.writer:
                other.writer.cancel()
        if completion(text) == "ambiguous" and draft.intent is None:
            draft.intent = self.launch(self.is_direct(text))
        if draft.opening:
            self._prepare_audio(draft)

    def permit(self):
        """Log the independent release decision, even when audio isn't ready."""
        if not self.permission:
            self.permission = True
            draft = self.selected
            self.trace.log("permission", quiet_ms=self.floor.quiet, text=draft.text)
            if not draft.writer:
                self._write_answer(draft)
            if not draft.has_token and not self.recovered and not draft.check_sources:
                due = self.stall_delay - (time.monotonic() - self.selected_at)
                self._stall_timer = asyncio.get_running_loop().call_later(max(0, due), self._check_stall, draft)
            if draft.opening:
                self._prepare_audio(draft)

    def _check_stall(self, draft):
        # Only a permitted answer can retire an entirely silent connection.
        # The ordinary error path rechecks ownership, pressure, elapsed time
        # and cost before it can submit the one allowed replacement.
        self._stall_timer = None
        if (
            self.permission and self.selected is draft and not draft.has_token
            and not self.recovered and not self.delivered and not self.floor.resumed
            and time.monotonic() - self.selected_at < 1.45
            and self.trace.ended is not True and self.speech.spare()
            and self.llm.retire_idle(draft.writer)
        ):
            self.trace.log("idle_connection_retired", provider="openai")

    def confirm(self):
        if not self.selected or self.final:
            raise RuntimeError("No pending primary final")
        self.permit()
        self.final = self.selected
        self.final.confirmed.set()
        # Opaque, serializable identity for this exact draft and epoch.
        self.final.generation = f"{self.epoch}:{uuid.uuid4().hex}"
        self.trace.log(
            "confirmed",
            quiet_ms=self.floor.quiet,
            hold_ms=round((time.monotonic() - self.selected_at) * 1000, 2),
        )
        # Preserve the exact hearing evidence used for the answer. A later
        # question should not turn an uncertain word into an established fact.
        content = (
            self.final.request if self.final.request != identity(self.final.text) else self.final.text
        )
        if self.final.joint_hearing:
            # Preserve both uncertainties for a subsequent correction.
            content = self.final.dispute
        self._append_history("user", content)
        return "end", self.final.text

    def _retry_current(self, draft):
        # A caller can resume while we back off or reopen the transport.
        return (
            draft is self.selected
            and not (self.packet_window and self.packet_window.blocked)
            and not self.floor.resumed
            and not self.delivered
            and self.trace.ended is not True
        )

    async def tokens(self, history, request, *, intent=False, dispute=None, retry_of=None):
        profile = DEFAULT if intent else self.profile
        system = INTENT if intent else self.prompt
        if self.barged and not intent:
            system += (
                "\nThe caller interrupted your previous speech. Attend to the new words. "
                "Do not restart or repeat the previous answer unless explicitly requested. "
                "If their meaning is unclear, ask briefly what they want to change."
            )
        if dispute is not None:
            if (
                intent
                or not self.resolve_disputes
                or not self.permission
                or (
                    self.selected is None
                    or self.selected.dispute != dispute
                    or self.selected.request != request
                )
            ):
                raise ProviderFault("Unconfirmed recognition dispute")
            system = response_instructions(
                self.notes, clarify=self.clarify_ambiguity, disputed=True, direct_values=self.direct_values
            )
            profile, request = DISPUTE_PROFILE, dispute
        body = request_body(
            profile,
            [
                {"role": "system", "content": system},
                *history,
                {"role": "user", "content": request},
            ],
            16 if intent else 256,
        )

        async for delta in self._deltas(body, intent=intent, retry_of=retry_of):
            yield delta

    def _can_check(self, draft):
        return (
            self.permission
            and self.verify_missed
            and draft.check_sources
            and self.drafts.get(draft.request) is draft
            and self._retry_current(draft)
        )

    async def _deltas(self, body, *, intent=False, retry_of=None, check=None):
        origin = dict(origin_turn=self.trace.turn, origin_attempt=self.trace.attempt)

        def record(**fields):
            self.trace.log("usage", intent=intent, **origin, **fields)

        def before_send():
            if check is not None and not self._can_check(check):
                raise ProviderFault("superseded source check")
            if retry_of is not None and not self._retry_current(retry_of):
                raise ProviderFault("superseded retry")
            task = asyncio.current_task()
            if task.cancelling():
                raise ProviderFault("superseded generation")
            receipt = charge(self.meter, body, record)
            self._admitted.add(task)
            self.trace.log("generation_sent", intent=intent, optional=optional_work.get())
            return receipt

        proof = ResponseText(body["model"])
        async with aclosing(self.llm.request(body, before_send=before_send)) as stream:
            async for event in stream:
                proof.observe(event)
                if event["type"] == "response.output_text.delta":
                    yield event["delta"]
                elif event["type"] == "response.completed":
                    if check is not None:
                        result = event.get("response") or {}
                        if result.get("status") != "completed" or result.get("model") != body["model"]:
                            raise ProviderFault("unconfirmed source plan")
                    return
        raise ProviderFault("incomplete response")

    async def _verified(self, draft, history):
        """A partial plan is never a phrase. No retries or unchecked fallback."""
        if not self._can_check(draft):
            raise ProviderFault("unconfirmed source check")
        records = evidence.dialogue(self.notes, history, draft.text)
        hint = draft.dispute or (draft.request if draft.request != identity(draft.text) else None)
        body = evidence.verified_request(records, hearing=hint, interrupted=self.barged)
        raw = ""
        async for delta in self._deltas(body, check=draft):
            if not draft.has_token:
                draft.has_token = True
                self.trace.log("source_check_started")
            raw += delta
            if len(raw) > 16384:
                raise ProviderFault("oversized source plan")
        if not self._can_check(draft):
            raise ProviderFault("superseded source check")
        try:
            spoken = evidence.verify(raw, records)
        except ValueError:
            self.trace.log("source_check_rejected")
            raise RejectedPlan("invalid source plan") from None
        if len(spoken) > 4096:
            raise ProviderFault("reply too large")
        self.trace.log("source_checked")
        return spoken

    async def is_direct(self, text):
        try:
            async with asyncio.timeout(1.0):
                optional_work.set(True)
                answer = "".join([t async for t in self.tokens([], text, intent=True)])
                direct = answer.strip() == "1"
                self.trace.log("intent", text=text, direct=direct)
                return direct
        except Exception:
            return False

    def _publish(self, draft, phrase):
        # A canceled model may still yield. An identical newer request
        # cannot confer publication rights on the retired writer.
        if self.drafts.get(draft.request) is not draft or not phrase:
            return
        if draft.phrases.qsize() >= 32:
            raise ProviderFault("reply backpressure")
        draft.phrases.put_nowait(phrase)
        if not draft.opening:
            draft.opening = phrase
            self.trace.log("opening", text=phrase)
            self._prepare_audio(draft)

    async def generate(self, draft, history):
        profile = DISPUTE_PROFILE if draft.dispute is not None else self.profile
        if draft.check_sources:
            profile = evidence.PROFILE
        model, tier = PROFILES[profile]
        try:
            async with asyncio.timeout(9):
                for attempt in range(2):
                    self.trace.log(
                        "draft_request",
                        text=draft.text,
                        model=model,
                        tier=tier,
                        dispute=draft.dispute is not None,
                        joint_hearing=draft.joint_hearing,
                        retry=bool(attempt),
                    )
                    optional_work.set(draft is not self.selected)
                    pending = answer = ""
                    try:
                        if draft.check_sources:
                            answer = await self._verified(draft, history)
                            self._publish(draft, answer)
                            self.trace.log("draft_result", prompt=draft.text, text=answer)
                            break
                        mode = {"dispute": draft.dispute} if draft.dispute is not None else {}
                        if attempt:
                            mode["retry_of"] = draft
                        async for delta in self.tokens(history, draft.request, **mode):
                            if not draft.has_token:
                                draft.has_token = True
                                self.trace.log("draft_token", text=draft.text)
                            pending += delta
                            answer += delta
                            if len(answer) > 4096:
                                raise ProviderFault("reply too large")
                            if boundary(pending):
                                self._publish(draft, pending.strip())
                                pending = ""
                        self._publish(draft, pending.strip())
                        if not draft.opening:
                            raise ProviderFault("empty response")
                        self.trace.log("draft_result", prompt=draft.text, text=answer)
                        break
                    except ProviderFault as exc:
                        if (
                            draft.check_sources
                            or attempt
                            or draft.has_token
                            or draft is not self.selected
                            or not self.recover(exc)
                        ):
                            raise
                        await asyncio.sleep(random.uniform(0.02, 0.08))
                        if not self._retry_current(draft):
                            raise
        except asyncio.CancelledError:
            # The end-of-queue sentinel wakes the reader. It never certifies
            # that an interrupted model response was complete.
            draft.error = ProviderFault("answer interrupted")
            raise
        except Exception as exc:
            draft.error = exc
            self.trace.log("draft_error", kind=type(exc).__name__)
        finally:
            if not draft.phrases.full():
                draft.phrases.put_nowait(None)

    def _prepare_audio(self, draft):
        # A speculative wording can do private writing only. Even when it predicts
        # the exact final request, wait for primary support before voicing.
        if (
            (draft.joined or draft.worded) and draft is not self.selected
            and self.planner.latest.get("primary") != draft.request
        ):
            return
        if draft.error or (self.text_only and not self.permission):
            return
        # Keep incomplete background from spending the single private voice
        # opportunity. Reconsider when semantic confirmation or permission arrives.
        if not self.permission and completion(draft.text) != "direct":
            if not (
                draft.intent
                and draft.intent.done()
                and not draft.intent.cancelled()
                and draft.intent.result()
            ):
                return
        existing = self.audio.get(draft.opening)
        if existing:
            if (
                draft is self.selected
                and not existing.ready
                and not existing.received_partial
                and self.recover(existing.error, voice=True)
            ):
                self.render(draft.opening, draft)
            return
        if self.selected is not draft:
            if self.selected or not self.speech.spare():
                return
            if not self.planner.audible_candidate(draft.request, quiet=self.floor.quiet):
                return
        self.render(draft.opening, draft)

    def render(self, text, owner):
        buffer = self.audio[text] = Audio()
        self._launch_writer(self.synthesize(text, buffer, owner, self.epoch), buffer, buffer.chunks)
        return buffer

    def _needs_voice(self, text, owner):
        # Another selected draft may legitimately own the same opening.
        # A failed answer cannot initiate or retry paid synthesis.
        target = self.selected or owner
        return target.error is None and (target is owner or target.opening == text)

    def _delivery(self, text, audio, owner, epoch, attempt):
        def live():
            return (
                epoch == self.epoch
                and self.audio.get(text) is audio
                and self.trace.ended is not True
                and not asyncio.current_task().cancelling()
                and (not owner.check_sources or self._can_check(owner))
                and self._needs_voice(text, owner)
            )

        def before_dispatch():
            if live():
                # A recovery probe can own the socket write on behalf of
                # the audio task. The buffer owner is the cancellation unit.
                self._admitted.add(audio.writer)
                return True
            if self.audio.get(text) is audio:
                self.audio.pop(text)
            return False

        def current():
            return (
                live()
                and self.final is owner
                and self.permission
                and self._retry_current(owner)
                and owner.opening == text
                and not audio.ready
            )

        def eligible():
            return (
                current() and not self.recovered
                and time.monotonic() - self.selected_at <= 1.5
                and len(self.llm.pending) < self.llm.capacity - 1
                and self.speech.spare()
            )

        def claim():
            audio.contested = True
            self.recovered = True
            self.trace.log("speech_retry", reason="no_first_packet", transport="http")

        return delivery(
            self.speech, text,
            enabled=self.recover_speech and not attempt and not self.recovered,
            eligible=eligible, current=current, claim=claim,
            live=before_dispatch, launch=self.launch, confirmation=owner.confirmed,
        )

    def _queue_audio(self, text, audio, pcm):
        if not audio.ready:
            if audio.onset:
                pcm = audio.onset + pcm
            samples = memoryview(pcm).cast("h")
            onset = next((i for i, x in enumerate(samples) if abs(x) > 140), None)
            if onset is None:
                return
            pcm = pcm[2 * max(0, onset - 192) :]
            # Wait for one 10 ms quantum after onset, even if that frame
            # straddles packets. Retain at most 192 + 239 mono samples.
            if len(samples) - onset < 240:
                if self.complete_voice:
                    raise ProviderFault("incomplete speech frame")
                audio.onset = pcm
                return
            audio.onset = b""
            self.trace.log("prepared_pcm", text=text)
            audio.ready = True
            audio.first = time.monotonic()
            if (
                self.selected
                and not self.final
                and self.selected.opening == text
                and self.audio.get(text) is audio
            ):
                self.input.reconsider()
        if audio.chunks.qsize() >= 64:
            raise ProviderFault("speech backpressure")
        audio.chunks.put_nowait(pcm)

    async def synthesize(self, text, audio, owner, epoch):
        def owns_buffer():
            # Current drafts may intentionally share one exact opening.
            # The same words on another buffer or turn confer no authority.
            return epoch == self.epoch and self.audio.get(text) is audio

        completed = False
        try:
            async with asyncio.timeout(10):
                for attempt in range(2):
                    try:
                        if not owns_buffer() or not self._needs_voice(text, owner):
                            if self.audio.get(text) is audio:
                                self.audio.pop(text)
                            self.trace.log("synthesis_skipped", reason="superseded")
                            return
                        # Only an exact selected opening or its authorized
                        # continuation can take a reserved speech slot.
                        optional_work.set(self.selected is None)
                        phrase = PhraseAudio(self.trace, complete=self.complete_voice, epoch=epoch, attempt=attempt)
                        try:
                            async with self._delivery(text, audio, owner, epoch, attempt) as stream:
                                async for pcm in stream:
                                    if not owns_buffer():
                                        return
                                    if not pcm:
                                        continue
                                    audio.received_partial = True
                                    phrase.receive(pcm)
                                    if not self.complete_voice:
                                        self._queue_audio(text, audio, pcm)
                            if not owns_buffer() or asyncio.current_task().cancelling():
                                return
                            pcm = phrase.finish()
                            if pcm:
                                self._queue_audio(text, audio, pcm)
                        finally:
                            phrase.report()
                        if not audio.ready:
                            raise ProviderFault("incomplete speech frame" if audio.onset else "empty audio")
                        completed = True
                        break
                    except ProviderFault as exc:
                        if not owns_buffer() or not self._needs_voice(text, owner):
                            return  # Never consume a replacement's retry.
                        if (
                            attempt
                            or audio.ready
                            or audio.received_partial
                            or not self.selected
                            or self.selected.opening != text
                            or not self.recover(exc, voice=True)
                        ):
                            raise
                        await asyncio.sleep(random.uniform(0.02, 0.08))
                        if not self.selected or self.selected.opening != text or not self._retry_current(self.selected):
                            raise
        except Exception as exc:
            audio.error = exc
            audio.chunks.put_nowait(exc)
        finally:
            # Cancellation and stale exits unblock the consumer but never
            # attest to a completed phrase, even after streaming a prefix.
            if not completed and audio.error is None:
                audio.error = ProviderFault("speech interrupted")
            if not audio.chunks.full():
                audio.chunks.put_nowait(None)

    def reply(self, text):
        return self._reply(text, self.final, self.epoch)

    async def _reply(self, text, draft, epoch):
        if epoch != self.epoch or draft is not self.final:
            return
        if not draft or identity(text) != identity(draft.text) or draft.claimed:
            raise RuntimeError("Changed or duplicate transcript")
        draft.claimed = True
        while (phrase := await draft.phrases.get()) is not None:
            if draft is not self.final:
                return
            if draft.error is not None:
                break
            draft.allowed.append(phrase)
            # Let one following phrase render while the first plays. Never
            # release it until the framework requests that exact phrase.
            if len(draft.allowed) <= 2 and phrase not in self.audio and self.speech.spare():
                self.render(phrase, draft)
            draft.released.append(phrase)
            yield Released(phrase + " ", draft.generation)
        if draft is not self.final:
            return
        if draft.error:
            # Only a local rejection of a complete, still-private plan ends
            # this reply cleanly. Propagating it tears down the SDK session.
            # Keep the error for diagnostics. Never retry, release or remember it.
            if (
                isinstance(draft.error, RejectedPlan)
                and draft.check_sources
                and not draft.opening
                and not draft.released
            ):
                draft.memory_closed = True
                self.trace.log("verified_reply_withheld")
                return
            self.trace.failure(draft.error)
            raise draft.error
        draft.complete = True

    def speak(self, text):
        # Equal words from an earlier answer do not authorize this queue.
        # Capture the owner synchronously, before the SDK awaits the stream.
        draft = self.final if isinstance(text, Released) and text.generation == self.generation else None
        return self._speak(text.strip(), draft, self.epoch)

    async def _speak(self, text, draft, epoch):
        if (
            epoch != self.epoch
            or draft is not self.final
            or not draft
            or not draft.allowed
            or draft.allowed[0] != text
        ):
            return
        draft.allowed.popleft()
        if draft.error is not None:
            self.trace.failure(draft.error)
            raise draft.error
        audio = self.audio.get(text) or self.render(text, draft)
        self.trace.log(
            "release",
            text=text,
            request=draft.text,
            prepared=audio.ready,
            ready_before_trigger=bool(audio.ready and audio.first <= self.selected_at),
        )
        started = False
        try:
            while (part := await audio.chunks.get()) is not None:
                if epoch != self.epoch or draft is not self.final:
                    return
                if self.packet_window and self.packet_window.blocked:
                    if not await self.packet_window.ready():
                        return
                    if (epoch != self.epoch or draft is not self.final or self.trace.ended is True
                            or (not started and self.floor.resumed)):
                        return
                if not started and draft.check_sources and (
                    not self._can_check(draft) or self.audio.get(text) is not audio
                ):
                    self.trace.log("verified_audio_withheld")
                    return
                if not started and self.complete_voice and (
                    self.trace.ended is True or self.floor.resumed or not self.permission
                    or self.selected is not draft or self.audio.get(text) is not audio
                ):
                    self.trace.log("complete_voice_withheld")
                    return
                if not started and audio.contested and (
                    self.trace.ended is True or self.floor.resumed or not self.permission
                ):
                    self.trace.log("recovered_audio_withheld")
                    return
                # A private prefix may be queued ahead of a later failure.
                # Recheck after any microphone hold, before the first sample.
                if not started and (failure := draft.error or audio.error):
                    self.trace.failure(failure)
                    raise failure
                if isinstance(part, Exception):
                    self.trace.failure(part)
                    raise part
                if not self.delivered and self.playout:
                    draft.receipt = self.playout.authorize()
                if draft.receipt:
                    draft.receipt.expect(part, first=not started)
                self.delivered = started = True
                yield part
            if draft is self.final and started and not audio.error:
                draft.voiced += 1
        finally:
            if self.audio.get(text) is audio:
                self.audio.pop(text)

    async def send(self, pcm):
        # LiveKit can flush synthetic silence after the controller has
        # stopped the call. It is no longer microphone input.
        if self.trace.ended is True:
            return
        if isinstance(self.input, Input) and self.input.failed:
            raise ProviderFault("recognition disconnected")
        try:
            await self._send(pcm)
        except Exception:
            # The output task can run while the SDK unwinds a failed write.
            # Notify the waiting reader and revoke authorization synchronously.
            if isinstance(self.input, Input):
                self.input.emit(ProviderFault("recognition write failed"))
            raise

    async def _send(self, pcm):
        self.mic.extend(pcm)
        if self._missed and not self._missed.live():
            self._missed.cancel()
        while len(self.mic) >= 640:
            block = bytes(self.mic[:640])
            del self.mic[:640]
            for offset in (0, 320):
                self.floor.push(
                    memoryview(block[offset : offset + 320]).cast("h"),
                    active=(
                        self.active or (self.selected is not None and self.final is None)
                        or self._missed is not None or self.floor.total <= self._missed_control_until
                    ),
                )
            if self.clarify_missed:
                self._mic_at = time.monotonic()
                if self._missed and self.floor.quiet < 1000:
                    self._missed.cancel()
            if self.packet_window:
                # Count after updating the acoustic state of every 10 ms
                # frame. PCM still queued by the SDK remains outstanding.
                self.packet_window.advance(len(block)//2)
            if self.playout and self.final and self.floor.last_restart >= 0:
                if self.floor.total - self.floor.last_restart < 60:
                    self.playout.hold(pending=True)
                if self.floor.voiced >= 160:
                    self.playout.listen()
            await self.input.send(block, floor=self.floor, minimum=self.threshold)
            if isinstance(self.input, Input) and self.input.failed:
                raise ProviderFault("recognition disconnected")
            if self.controls and self.playout and self.trace.ended is not True:
                audible = bool(self.final and self.delivered and self.playout.recently_audible())
                self.controls.feed(block, self.floor, audible, self.generation, self.trace)
                if self.controls.detected and self.final and self.controls.generation == self.generation:
                    self.input.reconsider()
            if self._missed and not self._missed.live():
                self._missed.cancel()
            if self.trace.ended is True:
                return
            if self.active and 40 <= self.floor.quiet < 60:
                # A private phrase that arrived during speech is reconsidered
                # once, at the first pause, only for a current hypothesis.
                for source in ("primary", "local", "secondary"):
                    draft = self.drafts.get(self.planner.latest.get(source))
                    if draft and draft.opening:
                        self._prepare_audio(draft)
            if (
                not self.native_end
                and not (self.packet_window and self.packet_window.blocked)
                and self.active
                and not self.forced
                and self.words
                and self.decoded_ms is not None
                and self.strategy not in HYBRID_STRATEGIES
            ):
                last_sound = self.floor.total - self.floor.quiet
                # A confidence update can justify preparing text while the
                # caller continues. Only an explicit primary eager end can
                # borrow one update interval from the acoustic wait.
                anticipate = self._eager_event or self.strategy == "openai"
                wait = max(
                    self.threshold - (80 if anticipate else 0),
                    300 if self.words < 3 or not self.eager else 0,
                )
                # ForceEndTurn finalizes the *last update*, even if newer audio was
                # sent. Require the decoder's received audio window to cover speech.
                if (
                    self.floor.quiet >= wait
                    and self.decoded_ms >= last_sound
                    and self.floor.last_restart <= self.decoded_ms
                    and completion(self.current_text) != "fragment"
                ):
                    if self.guard_last_word and defer_force(
                        self.words, self.current_scores, self._guard_covered_ms, last_sound
                    ):
                        if not self._guard_logged:
                            self._guard_logged = True
                            self.trace.log(
                                "manual_end_deferred",
                                quiet_ms=self.floor.quiet,
                                covered_ms=self._guard_covered_ms,
                                last_sound_ms=last_sound,
                            )
                        continue
                    turn = self.turn
                    covered_ms = self.decoded_ms
                    revision = self._resumptions
                    if await self.input.force(turn) and turn == self.turn and self.active:
                        # A delayed write may finish after TurnResumed. Keep
                        # the one-send rule, but never reinstate its old mark.
                        if revision != self._resumptions:
                            self.trace.log("manual_end_superseded")
                            continue
                        self.forced = True
                        self.floor.mark(covered_ms)
                        self.trace.log(
                            "manual_end_requested",
                            eager_event=self._eager_event,
                            wait_ms=wait,
                            quiet_ms=self.floor.quiet,
                            covered_ms=covered_ms,
                            last_sound_ms=last_sound,
                        )

    def _missed_after_split(self, text):
        # Require *two* explicit primary end windows and a separate
        # sustained microphone restart beyond both. A manual force alone,
        # an earlier update or an unaccounted tail cannot establish this.
        if not (
            self._split_from is not None and self._segment_end is not None
            and 0 < self._split_from < self._segment_end < self.floor.last_restart
            and text.startswith(self.carry + " ")
        ):
            return False
        # Joining two readings can hide a stop or acknowledgment. Neither
        # punctuation nor a preceding question should revoke a veto.
        parts = (text, self.carry, text[len(self.carry):])
        for part in parts:
            key = identity(part)
            if not key or control(key) or backchannel(key):
                return False
        return True

    def _can_commit(self):
        if self.packet_window and self.packet_window.blocked:
            return False
        draft = self.selected
        if not draft or self.final:
            return False
        age = time.monotonic() - self.selected_at
        if (
            self.barged
            and len(tokens(draft.text)) == 1
            and age < 1.5
            and self.controls.pending(self.floor)
        ):
            return False
        if self.floor.resumed:
            if age >= 3:
                self.trace.log(
                    "endpoint_abandoned",
                    reason="resumed",
                    quiet_ms=self.floor.quiet,
                    received_ms=self.floor.total,
                    covered_ms=self.decoded_ms,
                    restart_ms=self.floor.last_restart,
                )
                if self.clarify_missed and not control(draft.text):
                    self._mark_gap()
                ask = (
                    self.clarify_missed and not self.barged
                    and not control(draft.text) and self.floor.quiet >= 1000
                    and (not self.carry or self._missed_after_split(draft.text))
                )
                self.clear()
                if ask and self.playout and (sink := self.playout.missed_sink()):
                    self.playout.interrupt()
                    self._missed = Missed(self, sink)
            return False
        direct = None
        if draft.intent and draft.intent.done() and not draft.intent.cancelled():
            direct = draft.intent.result()
        if direct and draft.opening and draft.opening not in self.audio:
            self._prepare_audio(draft)
        wait = pause(draft.text, self.threshold, direct=direct)
        if self.floor.quiet < wait:
            if age > max(2, wait / 1000 + 1):
                self.trace.log("endpoint_abandoned", reason="no_pause", quiet_ms=self.floor.quiet)
                self.clear()
            return False
        self.permit()
        audio = self.audio.get(draft.opening)
        # A slow first sentence can still turn out to be a ruling. Permission
        # starts private work, but committing before reading that sentence would
        # bypass the conditional hold and discard a late correction.
        if self.floor.quiet < 1000 and (
            reversal_risk(draft.opening) if draft.opening else not draft.error
        ):
            if draft.opening and not draft.sensitive:
                draft.sensitive = True
                self.trace.log("conditional_hold", quiet_ms=self.floor.quiet)
            if age > 2:
                self.trace.log("endpoint_abandoned", reason="no_pause", quiet_ms=self.floor.quiet)
                self.clear()
            return False
        # Use time spent waiting for synthesis to listen for a continuation.
        return bool(draft.error or (audio and audio.ready) or self.floor.quiet >= max(wait, 720))

    def _start(self, index):
        split = self.selected is not None and self.final is None
        if split:
            # No repeat question across a chain of uncertain boundaries.
            self._split_from = self._segment_end if not self.carry else None
            self.carry = self.selected.text
            self.trace.log("continuation")
        if self.controls and not split:
            self.barged = self.controls.onset >= 0 or bool(
                self.final and self.playout and self.playout.recently_audible()
            )
            if self.final:
                self.answering = self.final.opening.rstrip().endswith("?")
        if self.playout and self.final:
            self.playout.interrupt()
        self.clear(split=split)
        # The deadline applies to the next onset, not to the recognition
        # result. Its final words can arrive seconds after the caller spoke.
        self._missed_control_active = self.floor.total <= self._missed_control_until
        self._missed_control_until = -1
        self.turn = index
        self.active = True
        return not split

    def _silence(self, source):
        if self.controls:
            self.controls.reset()
        self.barged = False
        self.clear()
        self.trace.log("control_stop", source=source)

    @staticmethod
    def _scores(data):
        # Empty primary updates may carry an explicit null word list.
        if Input.empty_update(data):
            return ()
        return tuple(item.get("confidence") for item in data.get("words", []) if isinstance(item, dict))

    async def events(self):
        # An SDK reader owns the ticket from its empty end through playback.
        # Reader cancellation, close and recognition failure all withdraw it.
        # A retiring reader must never cancel a newer reader's ticket.
        owned = None
        try:
            async with aclosing(self._events()) as stream:
                async for item in stream:
                    owned = self._missed
                    yield item
        except Exception:
            # This also covers malformed messages rejected by the consumer.
            if isinstance(self.input, Input):
                self.input.emit(ProviderFault("recognition event failed"))
            raise
        finally:
            if owned:
                owned.cancel("reader_closed")

    async def _events(self):
        while self.trace.ended is not True:
            if self.controls and self.controls.detected:
                if self.final and self.controls.generation == self.generation:
                    # A primary onset can be very late or absent. Interrupt the
                    # same output only, with an empty, balanced SDK turn. Leave
                    # any future primary text in its normal recognition queue.
                    self.answering = self.final.opening.rstrip().endswith("?")
                    self.playout.interrupt()
                    self.clear()
                    self.trace.log("control_interrupt")
                    yield "start", ""
                    yield "end", ""
                    continue
                if (
                    self.barged
                    and self.selected
                    and not self.final
                    and self.controls.veto(self.selected.text)
                    and not self.floor.resumed
                ):
                    self._silence("local")
                    yield "end", ""
                    continue
            if self.selected and not self.final and self.input.inbox.empty():
                if self._can_commit():
                    yield self.confirm()
                    continue
                if self.selected is None:
                    # Close the SDK input turn without inventing a transcript.
                    ticket = self._missed
                    yield "end", ""
                    if ticket and ticket.live():
                        yield "missed", ticket
                    elif ticket:
                        ticket.cancel()
                    continue
                try:
                    async with asyncio.timeout(0.01):
                        source, data = await self.input.receive()
                except TimeoutError:
                    continue
            else:
                source, data = await self.input.receive()
            if self.trace.ended is True:
                return
            if source == "recheck":
                # Return to the top so pending primary input wins. A ready
                # phrase never bypasses a pause, correction or selection.
                continue
            text = (data.get("transcript") or "").strip()
            event, index = data.get("event"), data.get("turn_index")
            if self._missed:
                # Flux also sends blank Updates before the next StartOfTurn.
                # Preserve their normal handling even when a ticket is live.
                if source != "primary" or not self.input.empty_update(data):
                    self._missed.cancel("recognition")
            confidence = data.get("end_of_turn_confidence") or 0
            scores = self._scores(data)
            if source != "primary":
                if source == "local" and event == "start":
                    self.trace.log("preview_onset", sample=data.get("sample"), received_ms=self.floor.total)
                if self.final and self.playout and source == "local" and event == "start":
                    if self.floor.total - data.get("sample", self.floor.total * 16) / 16 <= 160:
                        self.playout.hold(pending=True)
                        self.playout.listen()
                if self.active and text:
                    self.trace.log(
                        "preview", text=text, confidence=confidence, source=source,
                        sample=data.get("sample"), segment_start_sample=data.get("segment_start_sample"),
                        received_ms=self.floor.total,
                    )
                    # Local silence and speaker changes may disagree with Flux.
                    # A preview never gets endpoint authority.
                    self.propose(text, source, confidence=confidence, scores=scores)
                    # Re-evaluate the primary with new evidence, even when its
                    # own spelling did not change. An old cached answer may differ.
                    if self.current_text:
                        self.propose(
                            self.current_text,
                            "primary",
                            eager=self.eager,
                            confidence=self.current_confidence,
                            scores=self.current_scores,
                        )
                continue
            if index is not None and index <= self.finished:
                self.trace.log("stale_recognition", turn=index)
                continue
            if self.interjection is not None and index is not None and index > self.interjection:
                self.finished = self.interjection
                self.interjection = None
            # Protect one-word instructions and denials. Only nonlexical
            # acknowledgments during output qualify for reversible suppression.
            if (
                self.playout
                and self.final
                and event == "StartOfTurn"
                and self.playout.recently_audible()
                and (not text or backchannel(text))
            ):
                self.interjection = index
                self.playout.hold(pending=True)
                if not text:
                    self.playout.listen()
            if self.interjection is not None and self.interjection == index:
                if backchannel(text) or not text:
                    if event == "EndOfTurn":
                        self.playout.resume()
                        self.finished, self.interjection = index, None
                        self.trace.log("backchannel" if text else "silent_onset", turn=index)
                    continue
                # More words convert a tentative acknowledgment into a real turn.
                self.interjection = None
                if self._start(index):
                    yield "start", ""
            if event == "StartOfTurn":
                if self.active and index == self.turn:
                    continue
                if self.active:
                    raise ProviderFault("out of order recognition")
                if self._start(index):
                    yield "start", ""
            if not self.active or index != self.turn:
                continue
            if event == "TurnResumed":
                self._resumptions += 1
                self._eager_event = self.eager = self.forced = False
                self.floor.mark()
                self.planner.resume()
                self.trace.log("resumed")
                # Existing exact-input work remains private. It cannot be
                # released without a later primary end and a matching request.
            withdrawn = not text and event != "EndOfTurn" and bool(self.current_text)
            if withdrawn:
                # Neither a later preview nor a delayed opening can borrow
                # the previous confidence after the primary withdraws it.
                self.current_text, self.current_scores = "", ()
                self.current_confidence = 0.0
                self.words = 0
                self.eager = self._eager_event = False
                self.planner.withdraw_primary()
                self.trace.log("primary_withdrawn", reason=event)
            # A blank revision cannot cover old words. A text-only revision
            # cannot borrow the preceding window for an unaddressed force.
            if event != "EndOfTurn" and (not text or data.get("audio_window_end") is None):
                self.decoded_ms = None
            elif data.get("audio_window_end") is not None:
                self.decoded_ms = round(data["audio_window_end"] * 1000) - self.input.offset_ms
            if event == "EndOfTurn":
                self.active = False
                if index is not None:
                    self.finished = index
                self.trace.log(
                    "flux_trigger"
                    if self.strategy in {"adaptive", "assisted", "local-voice"}
                    else "transcription_trigger",
                    trigger=data.get("trigger"),
                    scores=list(scores),
                    covered_ms=self.decoded_ms if data.get("audio_window_end") is not None else None,
                    received_ms=self.floor.total,
                )
                missed = self._missed_control_active
                self._missed_control_active = False
                if missed and control(text):
                    self._silence("missed")
                    yield "end", ""
                    continue
                # Check the new segment on its own. An empty continuation
                # can be an unheard correction. Joining the preceding words
                # first would restore an obsolete request and commit it.
                if not text or (self.carry and not any(c.isalnum() for c in text)):
                    if self.carry:
                        self.trace.log("endpoint_abandoned", reason="empty_continuation")
                        self._mark_gap()
                    self.clear()
                    yield "end", ""
                    continue
                if self.carry:
                    text = (self.carry + " " + text).strip()
                    scores = ()
                if not self.forced:
                    self.floor.mark(
                        self.decoded_ms if data.get("audio_window_end") is not None else None
                    )
                elif data.get("audio_window_end") is not None and self.floor.uncovered(self.decoded_ms):
                    # Preserve any existing acoustic veto on a requested
                    # end. A shorter returned window can only add a veto.
                    self.floor.resumed = True
                if self.barged and not self.carry and not self.floor.resumed:
                    direct_stop = control(text, answering=self.answering)
                    if direct_stop or self.controls.veto(text):
                        self._silence("primary" if direct_stop else "local")
                        yield "end", ""
                        continue
                if data.get("audio_window_end") is not None:
                    self._segment_end = self.decoded_ms
                self.select(text, scores)
                continue
            if self.guard_last_word:
                # Never lend coverage to a text-only update or copy a score
                # to a later blank hypothesis. Previews cannot update this.
                self._guard_covered_ms = (
                    self.decoded_ms if text and data.get("audio_window_end") is not None else None
                )
                self._guard_logged = False
            if text:
                self.current_text, self.current_scores = text, scores
                self.current_confidence = confidence
                self.words = len(text.split())
                eager = event == "EagerEndOfTurn"
                self._eager_event = eager
                self.eager = eager or confidence >= 0.08
                self.trace.log(
                    "proposal" if eager else "raw_interim",
                    covered_ms=self.decoded_ms,
                    received_ms=self.floor.total,
                    text=text,
                    confidence=confidence,
                    scores=list(scores),
                )
                partial = self.strategy in {"openai", *HYBRID_STRATEGIES} and event == "Update"
                self.propose(
                    text,
                    "partial" if partial else "primary",
                    confidence=confidence,
                    eager=eager,
                    scores=scores,
                )
            if withdrawn or event == "TurnResumed":
                # Preserve a newly supported identical request. A preceding
                # silent update may already have cleared the primary words.
                self._retire_waiting()


@asynccontextmanager
async def adaptive_audio(spec, trace):
    if (
        spec.get("local")
        or spec.get("condition") != "live"
        or not spec.get("cloud")
        or spec.get("worker") not in ("livekit", "pipecat")
        or spec.get("cloud_strategy") not in ADAPTIVE_STRATEGIES
    ):
        raise ValueError("Invalid adaptive call")
    meter = RecordedMeter(LEDGER, trace)
    try:
        async with aiohttp.ClientSession() as session:
            agent = Adaptive(session, trace, spec, meter)
            startups = [
                asyncio.create_task(operation)
                for operation in (
                    agent.input.start(),
                    agent.llm.connect(),
                    agent.speech.start(),
                )
            ]
            try:
                async with asyncio.timeout(12):
                    await asyncio.gather(*startups)
                trace.log(
                    "cloud_ready",
                    model=agent.model,
                    tier=agent.tier,
                    strategy=agent.strategy,
                    normalization=(
                        agent.speech.channel.params.get("apply_text_normalization")
                        if isinstance(agent.speech, Flash)
                        else None
                    ),
                )
                async with protect_playout(trace, clarify_missed=agent.clarify_missed) as agent.playout:
                    yield agent
            finally:
                for task in startups:
                    task.cancel()
                await asyncio.gather(*startups, return_exceptions=True)
                agent.clear()
                if agent.controls:
                    await agent.controls.close()
                await asyncio.gather(*tuple(agent.tasks), return_exceptions=True)
                await asyncio.gather(
                    agent.input.close(), agent.llm.close(), agent.speech.close(), return_exceptions=True
                )
    finally:
        meter.close()
