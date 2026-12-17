"""Optional read-only office hours fast path. Neither input files nor answers live here."""

from __future__ import annotations

import re

# A conservative allowlist. Any unseen qualifier, correction or request takes the full path.
SAFE = set(
    """what when time are is your the do does you office front desk open opens close closes
opening closing hours in at for morning evening today please i if want to come by visit
people who visitors appointments my paperwork person with without an appointment stop
pick up after work information can could tell me regular business usual know need""".split()
)


def hours_question(text):
    words = re.findall(r"[a-z0-9]+", text.casefold())
    if not words or not set(words) <= SAFE or not {"when", "what"}.intersection(words):
        return None
    if "hours" in words and not set(words).intersection({"close", "closes", "open", "opens", "closing"}):
        return "What are your opening and closing hours? Give only the times."
    if not {"time", "when"}.intersection(words):
        return None
    verbs = {
        "open" if w in ("open", "opens") else "close"
        for w in words
        if w in ("open", "opens", "close", "closes")
    }
    if len(verbs) != 1 or "hours" in words:
        return None
    if not re.search(
        r"\b(do you|does (the |your )?(front desk|office)) (open|close)\b", " ".join(words)
    ):
        return None
    return f"What time do you {verbs.pop()}? Give only the time."


class Prediction:
    """Only the confirmed transcript can release a speculative reply."""

    def __init__(self, trace, enabled):
        self.trace = trace
        self.enabled = enabled
        self.pending = None
        self.offered = False

    def update(self, text):
        if not self.enabled or not text:
            return "pass", text
        topic = hours_question(text)
        if self.pending:
            if self.pending == topic:
                return "hold", None
            # Flux can send the last syllable of an unfinished word ("in per…").
            # Keep the draft private for that prefix. A final still needs an exact match.
            words = re.findall(r"[a-z0-9]+", text.casefold())
            if (
                topic is None
                and words
                and words[-1] not in SAFE
                and not text.endswith(("?", ".", "!"))
                and any(w.startswith(words[-1]) for w in SAFE)
                and hours_question(" ".join(words[:-1])) == self.pending
            ):
                return "hold", None
            self.trace.log("prediction_discarded", text=self.pending)
            self.pending = None
            return "cancel", text
        if topic and not self.offered:
            self.offered = True
            self.pending = topic
            self.trace.log("prediction_started", text=topic)
            return "prepare", topic
        return "pass", text

    def final(self, text):
        topic = hours_question(text)
        self.trace.log("raw_final", text=text)
        if self.pending:
            name = "prediction_accepted" if topic == self.pending else "prediction_discarded"
            self.trace.log(name, text=self.pending)
        self.pending = None
        self.offered = False
        return topic or text
