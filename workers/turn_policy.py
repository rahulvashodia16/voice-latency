"""Causal microphone and transcript features for the optional adaptive cloud path.

No caller manifests, canned replies, imported answer lists or future audio. All
state here belongs to one conversation. Only primary final text can be committed.
"""

import calendar
import json
import math
import re
from collections import defaultdict, deque


def identity(text):
    """Formatting differences only. Keep case, signs and internal punctuation."""
    return " ".join(text.split()).replace("’", "'").rstrip("?!.")


def tokens(text):
    return tuple(w.strip('.,?!:;…“”"()').casefold().replace("’", "'") for w in text.split())


# Do not offer the model substitutions for quantities, polarity, commitments,
# operators, relative time or grammatical glue. This is a conservative English
# ambiguity filter, not an intent parser. Signs, digits and contractions also fail
# the letters-only check. The primary transcript remains intact in every case.
_PROTECTED = frozenset(
    """
zero one two three four five six seven eight nine ten eleven twelve dozen
thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty
fifty sixty seventy eighty ninety hundred thousand million billion trillion
first second third fourth fifth sixth seventh eighth ninth tenth last next previous
single double triple couple half quarter decimal point plus minus
positive negative above below under over before after since until early late
today tomorrow yesterday now soon morning afternoon evening night midnight noon
new old small smaller large larger all any more most less least few fewer each every
must have need should shall would could will may might can cannot cant not never
nothing neither nor only none yes no yeah nope true false wrong right left
accept reject approve decline change cancel keep remove delete add undo send
open close start stop wait hold resume continue instead actually sorry correction
decrease increase higher lower near far from into with without between than
this that here there then when where what which why who whom whose how
their theirs his hers him her mine your yours our ours them they you she
dollar cent pound euro rupee coin gram kilogram milligram millilitre milliliter
litre liter metre meter kilometre kilometer yard foot inch mile ounce percent
hour minute day week month year date time duration price total cost
""".split()
) | {x.casefold() for x in (*calendar.day_name, *calendar.month_name)}


def _content(word):
    return (
        len(word) >= 4
        and word.isalpha()
        and word not in _PROTECTED
        and word.removesuffix("s") not in _PROTECTED
        and not word.endswith(("teen", "ieth"))
    )


class Evidence:
    """Retain aligned word disagreements, including revisions within one decoder."""

    def __init__(self):
        self.history = deque(maxlen=48)
        self._names = deque(maxlen=24)
        self._complete_local = None

    def reset(self):
        self.history.clear()
        self._names.clear()
        self._complete_local = None

    def observe(self, text, source):
        words = tokens(text)
        if 3 <= len(words) <= 120:
            # A confident spelling from a single recognizer can still be
            # a homophone. A separate decoder may consistently capitalize an
            # interior name. Never confer a second vote on a repeated interim.
            if source == "local":
                self._complete_local = words if text.rstrip().endswith((".", "!", "?")) else None
                raw = text.split()
                for i in range(1, len(raw) - 1):
                    label = raw[i].strip('.,?!:;…“”\\"()')
                    if (
                        label.istitle()
                        and _content(words[i])
                        and not raw[i - 1].endswith((".", "?", "!", ":"))
                    ):
                        self._names.append((words[: i + 2], label))
            item = (words, source)
            if not self.history or self.history[-1] != item:
                self.history.append(item)

    def closed_segment(self, text):
        """At a confirmed split the last word now has a real right boundary.

        Keep one very close content-word disagreement as evidence, never
        substitute it into the transcript. A new question cannot inherit it.
        """
        a = tokens(text)
        b = self._complete_local
        if not b or len(a) < 4 or a[:-1] != b[:-1]:
            return None
        x, y = a[-1], b[-1]
        if not _content(x) or not _content(y) or len(x) != len(y):
            return None
        if sum(u != v for u, v in zip(x, y, strict=True)) != 1:
            return None
        return x, y

    def request(self, text, scores=()):
        ref = tokens(text)
        if not 3 <= len(ref) <= 120:
            return text
        candidates = defaultdict(set)
        for other, source in reversed(self.history):
            if len(other) > len(ref) or len(other) < 3:
                continue
            changed = [i for i, (a, b) in enumerate(zip(other, ref, strict=False)) if a != b]
            if len(changed) != 1:
                continue
            i = changed[0]
            a, b = ref[i], other[i]
            if i == 0 or not _content(a) or not _content(b):
                continue
            if a.startswith(b) or b.startswith(a):
                continue  # A word still being decoded.
            if len(other) < len(ref) and i == len(other) - 1:
                continue  # No right anchor in this partial.
            candidates[(i, b)].add(source)
        choices = []
        for (i, word), sources in candidates.items():
            strong = len(scores) == len(ref) and scores[i] is not None and scores[i] >= 0.97
            named = None
            if "local" in sources and i + 1 < len(ref):
                prefix = (*ref[:i], word, ref[i + 1])
                names = [s for w, s in self._names if w == prefix]
                if len(names) >= 2 and names[-1] == names[-2]:
                    named = names[-1]
            if (strong or i == len(ref) - 1) and len(sources) < 2 and not named:
                continue
            choices.append((len(sources), i, named or word))
        if not choices:
            return text
        # One localized hint, deterministic on the same evidence. Never pass an
        # entire preview as a replacement instruction, even for strong agreement.
        _, i, word = max(choices, key=lambda x: x[0])
        return json.dumps(
            dict(transcript=text, uncertain_word=ref[i], other_hearing=word),
            ensure_ascii=False,
            separators=(",", ":"),
        )


class Floor:
    """Ten-millisecond 16 kHz input. Learn background from the quietest frames.

    Centering suppresses DC. Keep the noise estimate fixed during a turn so
    sustained speech cannot teach the detector to classify it as silence.
    """

    def __init__(self):
        self.quiet = self.voiced = 0
        self.noise = 0.0
        self._ambient = deque(maxlen=200)
        self._recent = deque(maxlen=5)
        self.total = 0
        self.resumed = False
        self._restart = None
        self.last_restart = -1
        self._last_cluster = -1
        self._tail_until = 0

    def uncovered(self, covered_ms):
        """Has the microphone already heard a restart or sustained speech beyond this window?"""
        return covered_ms is not None and (
            self.last_restart > covered_ms or self._last_cluster > covered_ms + 110
        )

    def mark(self, covered_ms=None):
        # A delayed decoder can finish while we already have the complete
        # next phrase in memory, including its following silence. Remember
        # the newest sustained phonation in the microphone's sample clock.
        if covered_ms is None:
            self._recent.clear()
        self.resumed = self.uncovered(covered_ms)
        # A neural end can arrive during the tail of the last phone. The
        # ordinary quiet threshold still applies. A new onset after a gap
        # or sustained, unaccounted speech vetoes release independently.
        connected = covered_ms is not None and self.quiet < 110
        self._tail_until = min(self.total, covered_ms) + 110 if connected else 0

    minimum_rms = 85

    @classmethod
    def certainly_quiet(cls, frame):
        # Test centered RMS using integers and the lowest possible threshold,
        # before the ambient estimate can learn the caller's first syllable.
        if len(frame) != 160 or getattr(frame, "format", None) != "h":
            return False
        return 160 * sum(x*x for x in frame) - sum(frame)**2 <= (160 * cls.minimum_rms)**2

    def push(self, frame, *, active):
        if len(frame) != 160:
            raise ValueError("Expected 10 ms of mono input at 16 kHz")
        self.total += 10
        rms = math.sqrt(max(0, sum(x * x for x in frame) / 160 - (sum(frame) / 160) ** 2))
        if not active and (len(self._ambient) < 20 or rms < max(900, self.noise * 2.5)):
            self._ambient.append(rms)
            if len(self._ambient) < 20 or self.total % 100 == 0:
                self.noise = min(650, sorted(self._ambient)[len(self._ambient) // 5])
        speech = rms > max(self.minimum_rms, 2.15 * self.noise)
        if speech and self.quiet >= 110:
            self._restart = self.total
        self.quiet = 0 if speech else self.quiet + 10
        self.voiced = self.voiced + 10 if speech else 0
        self._recent.append(self.total if speech else 0)
        if sum(bool(t) for t in self._recent) >= 3:
            self._last_cluster = [t for t in self._recent if t][-3]
            restart = self._restart is not None and self.total - self._restart <= 50
            if restart:
                self.last_restart = self._restart
            if restart or (speech and self.total > self._tail_until):
                self.resumed = True
            self._restart = None
        return speech


_UNFINISHED = frozenset(
    """
a an the to my your his her our their or and but if because while that between
through about regarding for with at of from than into whether until versus
would could should shall can please also then um uh erm
""".split()
)
_QUESTION = re.compile(
    r"^(what|who|where|when|why|how|which|can|will|should|would|could|is|are|do|does|did|has|have|was|were)\b",
    re.I,
)


def completion(text):
    """A local safety prior. A mispunctuated statement needs more evidence."""
    clean = text.strip()
    seq = tokens(clean)
    if (
        len(seq) == 2
        and seq[1] in {"you", "we", "they", "he", "she", "i", "it"}
        and _QUESTION.match(clean)
    ):
        return "fragment"
    # Dictation often confuses a trailing homophone or a stranded preposition
    # with an unfinished phrase. Defer to semantic confirmation, including for
    # a question which follows a statement. Never accelerate a bare fragment.
    tail = re.split(r"[.!]\s+", clean)[-1]
    if (
        clean.endswith("?")
        and len(tail.split()) >= 4
        and seq[-1] in _UNFINISHED
        and seq[-1] not in {"or", "and", "if", "but", "because", "um", "uh", "erm"}
    ):
        return "ambiguous"
    if len(seq) >= 4 and _QUESTION.search(clean) and seq[-1] in {"like", "want", "need"}:
        return "ambiguous"
    if (
        not seq
        or clean.endswith((",", "-", "—", "…", "...", ":"))
        or seq[-1] in _UNFINISHED
        or (not clean.endswith("?") and seq[-1] in {"i", "we", "like", "want", "need"})
    ):
        return "fragment"
    if clean.endswith("?") or (len(seq) >= 4 and _QUESTION.search(clean)):
        return "direct"
    return "ambiguous"


def pause(text, minimum, *, direct=None):
    state = completion(text)
    if state == "fragment":
        return max(minimum, 1150)
    if direct or (direct is None and state == "direct"):
        return max(minimum, 310 if len(text.split()) < 3 else 0)
    return max(minimum, 1000)


class Planner:
    """Private work admission. Final generation and confirmation bypass the quotas."""

    def __init__(self, *, max_drafts=8, max_speech=2, coordinate=False, note_sounds=None):
        self.note_sounds = note_sounds
        self.coordinate = coordinate
        self._joined = None
        self._local_at = self._primary_at = -math.inf
        self._primary_text = None
        self.max_drafts = max_drafts
        self.max_speech = max_speech
        self.evidence = Evidence()
        self.started = {}
        self.voicing = set()
        self._ready = set()
        self.latest = {}
        self.spent = 0
        self.syntheses = 0
        self._last_early = self._split_early = -math.inf
        self._length = {}

    def withdraw_primary(self):
        """A blank interim revokes primary readiness. Preserve other observations."""
        self.latest.pop("primary", None)
        self._length.pop("primary", None)
        self._primary_at = -math.inf
        self._primary_text = None
        self._ready.clear()

    def resume(self, *, split=False, prefix=""):
        # A resumed turn invalidates authorization. Keep evidence within the same
        # recognizer segment, never across a forced split. Quotas span both.
        self.latest.clear()
        self._length.clear()
        self._local_at = self._primary_at = -math.inf
        self._primary_text = None
        self.voicing.clear()
        self._ready.clear()
        if split:
            self._joined = None
            if prefix and self.coordinate:
                pair = self.evidence.closed_segment(prefix)
                if pair:
                    self._joined = (" ".join(prefix.split()).replace("’", "'"), pair)
            self._split_early = self._last_early
            self.started.clear()
            self.evidence.reset()

    def _worth_starting(self, source, now, n, segment, confidence, strong, state, text):
        # During ongoing speech prefer the decoder with more right context.
        # Keep two slots for corrections and confirmed provider updates.
        if n < 4 or (segment is not None and segment < 3):
            return False
        if source == "local":
            if n < self._length.get("primary", 0) or not text.rstrip().endswith(("?", ".", "!")):
                return False
            if state != "direct" and not text.rstrip().endswith("?"):
                return False
            delay = 0.12 if self.spent < 3 else 0.06
            # Pace short revisions only while the primary is progressing.
            # Never wait for it to start or catch up to a private preview.
            if self.started and now - self._primary_at <= 0.40:
                if n < 6:
                    delay = 0.40
                elif (
                    n > self._length["primary"]
                    and self.started.get(self.latest["primary"]) == self._last_early
                ):
                    # The next word has arrived since the primary draft.
                    delay = 0.06
            reserve = min(2, self.max_drafts // 2)
            return self.spent < self.max_drafts - reserve and now - self._last_early >= delay
        ahead = self._length.get("local", 0) > n + 1 and now - self._local_at < 0.40
        return strong and not (ahead and confidence < 0.30)

    def observe(
        self, text, source, now, *, eager=False, confidence=0.0, quiet=0, scores=(), segment=None
    ):
        """Return (request, may_voice) or None. 'now' is monotonic seconds."""
        growing = source in {"partial", "local"}
        if source == "partial":
            source = "primary"
        self.evidence.observe(text, source)
        request = self.final(text, scores)
        previous = self.latest.get(source)
        self.latest[source] = request
        n = len(text.split())
        self._length[source] = n
        if source == "local":
            self._local_at = now
        elif source == "primary":
            # Local updates recheck the same primary transcript. A new
            # hearing hint alone is not fresh evidence of primary progress.
            current = identity(text)
            if current != self._primary_text:
                self._primary_text, self._primary_at = current, now
        state = completion(text)
        strong = eager or confidence >= 0.08 or quiet >= 80
        plausible = strong or confidence >= 0.03 or ((growing or source != "primary") and n >= 4)
        if (
            source == "local"
            and not strong
            and (
                n < 4
                or not text.rstrip().endswith(("?", ".", "!"))
                or (state != "direct" and not text.rstrip().endswith("?") and quiet < 30)
            )
        ):
            return None
        if not plausible or (n < 3 and not eager and quiet < 120) or state == "fragment":
            return None
        if request not in self.started:
            # Local and provider partials can be two differently delayed views
            # of the same prefix. Never delay an eager end or real quiet.
            if (
                self.coordinate
                and not eager
                and quiet < 80
                and not self._worth_starting(source, now, n, segment, confidence, strong, state, text)
            ):
                return None
            # Reserve one early ticket for a late high-confidence update. Only
            # throttle weak hypotheses. A correction can supersede one at once.
            reserve = 0 if strong else (2 if growing and self.max_drafts > 4 else 1)
            if source == "local" and quiet < 40 and self.max_drafts >= 6:
                reserve = 2
            if self.spent >= self.max_drafts - reserve:
                return None
            interval = 0.10 if growing and text.rstrip().endswith(("?", ".", "!")) else 0.20
            if not self.coordinate and not strong and now - self._last_early < interval:
                return None
            self._last_early = now
            self.started[request] = now
            self.spent += 1
        voice = (
            strong
            or (growing and text.rstrip().endswith((".", "!", "?")))
            or (state == "direct" and n >= 5)
        )
        if voice:
            self.voicing.add(request)
        if source == "primary" and (eager or confidence >= 0.08):
            self._ready.add(request)
        if request == previous and not voice:
            return None
        return request, voice

    def refused(self, request):
        """This request was never submitted. Keep it eligible for a later update."""
        if request in self.started:
            # A burst can be withdrawn while the writers wait for the same
            # connection. Roll back to the latest remaining start, even if
            # removal order differs. Keep pacing across a real split.
            del self.started[request]
            self._last_early = max(self.started.values(), default=self._split_early)
            self.spent -= 1

    def audible_candidate(self, request, *, quiet=0):
        """Check again when text is ready. A superseded draft must not spend TTS."""
        if self.syntheses >= self.max_speech:
            return False
        if request not in self.voicing or request not in self.latest.values():
            return False
        # Exact agreement permits spending on a private phrase while the
        # speaker finishes. It confers no permission to release samples.
        primary = self.latest.get("primary")
        agreed = request == primary and any(
            alt == request for src, alt in self.latest.items() if src != "primary"
        )
        if not agreed and request not in self._ready and quiet < 40:
            return False
        # A longer independent hypothesis makes a shorter prefix a poor
        # bet for the one voice slot. Selection always bypasses this filter.
        length = max(self._length[src] for src, value in self.latest.items() if value == request)
        if length < max(self._length.values()):
            return False
        if primary in self._ready and request != primary:
            return False
        self.syntheses += 1
        return True

    def final(self, text, scores=()):
        primary = identity(text)
        prompt = self.evidence.request(primary, scores)
        if prompt == primary and self._joined and primary.startswith(self._joined[0] + " "):
            original, alternate = self._joined[1]
            return json.dumps(
                dict(transcript=primary, uncertain_word=original, other_hearing=alternate),
                ensure_ascii=False,
                separators=(",", ":"),
            )
        if self.note_sounds is not None:
            phonetic = self.note_sounds.request(primary)
            if prompt == primary:
                return phonetic
            if phonetic != primary:
                # A noisy interim can repeat an ordinary word already in
                # the question at the name's position. That is not a second
                # spelling. Preserve independent evidence at any other slot.
                heard = json.loads(prompt)
                if (
                    heard["other_hearing"].casefold() in tokens(primary)
                    and heard["uncertain_word"].casefold() == json.loads(phonetic)["uncertain_word"]
                ):
                    return phonetic
        return prompt
