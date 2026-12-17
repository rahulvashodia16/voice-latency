"""An optional local cue for Flux. Only Flux's actual final can release speech."""

import re

from workers.anticipate import Prediction, hours_question

INCOMPLETE = set(
    "i the for to an a in on at if of and my by with without after who want need do does your".split()
)


class QuietEnd(Prediction):
    def __init__(self, trace):
        super().__init__(trace, True)
        self.last = ""
        self.lead_ms = 0
        self.quiet_ms = 0
        self.sent = False

    def update(self, text):
        self.last = text
        if (
            self.pending
            and not hours_question(text)
            and not re.search(
                r"\b(sorry|actually|mean|instead|no|cancel|wait|stop that|change|rather|correction)\b",
                text,
                re.I,
            )
        ):
            # A changing partial may keep a draft private. It can never release it.
            return "hold", None
        state, topic = super().update(text)
        if state == "prepare":
            self.lead_ms = 0
            self.quiet_ms = 0
        return state, topic

    def request_end(self, packet):
        if not self.pending or self.sent:
            return False
        if len(packet) != 1280:
            raise ValueError("Expected 40 ms at 16 kHz, mono PCM16")
        audio = memoryview(packet).cast("h")
        self.lead_ms += 40
        for i in range(0, len(audio), 160):
            frame = audio[i : i + 160]
            self.quiet_ms = self.quiet_ms + 10 if max(frame) < 460 and min(frame) > -460 else 0
        if self.lead_ms < 640 or self.quiet_ms < 70 or hours_question(self.last) != self.pending:
            return False
        words = re.findall(r"[a-z0-9]+", self.last.casefold())
        if len(words) < 7 or words[-1] in INCOMPLETE:
            return False
        self.sent = True
        self.trace.log("manual_end_requested", quiet_ms=self.quiet_ms, lead_ms=self.lead_ms)
        return True

    def final(self, text):
        self.sent = False
        self.last = ""
        return super().final(text)
