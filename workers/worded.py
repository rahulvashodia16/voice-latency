"""Propose an ordinary spoken English spelling for one private draft.

Only an unmodified primary request can select an answer. Neither
identity nor primary or alternative-hearing evidence consult this module.
"""

import re

from workers.turn_policy import Planner, identity

UNITS = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "zero ten twenty thirty forty fifty sixty seventy eighty ninety".split()
INTEGER = re.compile(r"(0|[1-9][0-9]{0,2})([,.!?]?)")


def cardinal(n):
    if n < 20:
        return UNITS[n]
    if n < 100:
        stem, tail = TENS[n // 10], n % 10
    else:
        stem, tail = UNITS[n // 100] + " hundred", n % 100
    return stem + (" " + cardinal(tail) if tail else "")


def private_request(text):
    """Decline attached signs, decimals, codes and mixed numeric formats."""
    if not text or len(text) > 4096 or not any(c.isdecimal() for c in text):
        return None
    pieces = text.split()
    last = changed = False
    for i, word in enumerate(pieces):
        if not any(c.isnumeric() for c in word):
            last = False
            continue
        match = INTEGER.fullmatch(word)
        if not match or last or (i and pieces[i - 1] in {"+", "-", "−", "$", "£", "€", "#", "/"}):
            return None
        n, mark = match.groups()
        reading = cardinal(int(n))
        if not i or pieces[i - 1].endswith((".", "!", "?")):
            reading = reading.capitalize()
        pieces[i] = reading + mark
        last = changed = True
    result = identity(" ".join(pieces))
    if changed and len(result) <= 4096:
        return result
    return None


class Worded(Planner):
    """Redirect an already admitted draft, without changing what was heard."""
    candidate = None
    changed = 0

    def observe(self, text, source, now, **options):
        self.candidate = None
        before = self.spent
        result = super().observe(text, source, now, **options)
        if not result or source != "local" or self.spent <= before:
            return result
        request = result[0]
        if request != identity(text):
            return result
        alternate = private_request(text)
        if not alternate or self.final(alternate) != alternate:
            return result
        self.voicing.discard(request)
        if alternate in self.started:
            self.refused(request)
            return None
        self.started[alternate] = self.started.pop(request)
        self.candidate = alternate
        self.changed += 1
        return alternate, False

