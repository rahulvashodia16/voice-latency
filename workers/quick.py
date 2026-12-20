"""Private drafts for partial transcripts. The receptionist prompts are benchmark-only."""

BRIEF = """Fictional desk. Give a direct spoken answer in at most seven words. No lead-in.
Use only these facts. Hours are nine AM to five PM. No days specified. Say just the time requested.
The only appointment available is Thursday at three PM. State day, time and availability for a matching request or acceptance of an offer. Never claim a booking.
Honor the last correction. If the caller refers to a day or time without identifying it and there is no earlier offer, ask which day and time, without suggesting a slot. Never invent missing details."""


COMPACT = """Fictional appointment desk. Answer in five words or fewer. Use digits, AM or PM. No filler.
Hours are 9 AM to 5 PM. Days unspecified. Give only the requested time for hours questions.
Only Thursday 3 PM is available. Give the day, time and availability for a matching request or accepted offer. Never claim a booking.
Honor the final correction. For vague references without an earlier offer, ask which day and time without proposing a slot. Never invent missing details."""

DRAFT_PROMPTS = {"H": BRIEF, "H5": COMPACT, "G5": COMPACT + " Use terminal punctuation."}


class GeneralDraft:
    """Start private drafts on terminal punctuation. Only Flux may end a turn."""

    def __init__(self, trace):
        self.trace = trace
        self.pending = None
        self.started = 0

    def update(self, text, *, eager=None):
        text = text.strip()
        # Live callers often give background before asking their question.
        # Only recorded trials speculate on a period without a provider hint.
        if eager is None:
            eager = text.endswith(("!", "."))
        if self.pending:
            if text == self.pending:
                return "hold", None
            self.trace.log("prediction_discarded", text=self.pending)
            self.pending = None
            return "cancel", text
        if (
            self.started < 2
            and (eager or text.endswith("?"))
            and text[:-1].strip()
            and not text.endswith("...")
        ):
            self.pending = text
            self.started += 1
            self.trace.log("prediction_started", text=text)
            return "prepare", text
        return "pass", text

    def final(self, text):
        text = text.strip()
        self.trace.log("raw_final", text=text)
        if self.pending:
            name = "prediction_accepted" if text == self.pending else "prediction_discarded"
            self.trace.log(name, text=self.pending)
        self.pending = None
        self.started = 0
        return text
