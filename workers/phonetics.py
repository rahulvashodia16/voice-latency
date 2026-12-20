"""Optional ambiguity check using exact CMUdict pronunciations in call notes.

The index is public and stateless. The intersection with call notes belongs
to one session. It cannot supply a spelling absent from the current notes.
"""

import json
import re
from collections import defaultdict
from functools import cache
from pathlib import Path

from workers.turn_policy import _content

_NAMES = re.compile(r"(?<![\w'’-])[A-Z][a-z]{3,63}(?![\w'’-])")
_TERMS = re.compile(r"(?<![\w'’-])[A-Za-z]{4,64}(?![\w'’-])")
_SPELLING = re.compile(
    r"\b(?:spell(?:ed|t|ing)?|spelt|letters?|initials?|hyphen|apostrophe)\b"
    r"|\b(?:[a-z][ .-]+){2,}[a-z]\b|\b(?:with|ending in|starts with)\s+(?:an? )?[a-z]\b",
    re.I,
)


@cache
def _pronunciations():
    index = defaultdict(set)
    path = Path(__file__).with_name("lexicon") / "english.tsv"
    with path.open(encoding="ascii") as f:
        for row in f:
            sound, spellings = row.rstrip("\n").split("\t")
            for word in spellings.split():
                index[word].add(sound)
    return {word: frozenset(v) for word, v in index.items()}


class NoteSounds:
    def __init__(self, notes):
        names = {m[0].casefold() for m in _NAMES.finditer(notes)}
        names = {word for word in names if _content(word)}
        self.matches = defaultdict(set)
        if len(names) < 2:
            return
        index = _pronunciations()
        sounds = defaultdict(set)
        for name in names:
            for sound in index.get(name, ()):
                sounds[sound].add(name)
        for group in sounds.values():
            for name in group:
                self.matches[name].update(group - {name})

    def request(self, primary):
        """Use one exact spelling and one possible alternate, never a correction."""
        if (
            not self.matches
            or not 3 <= len(primary.split()) <= 120
            or any(c in primary for c in "[]{}")
            or _SPELLING.search(primary)
        ):
            return primary
        words = [m[0].casefold() for m in _TERMS.finditer(primary)]
        hits = [word for word in words if self.matches.get(word)]
        if len(hits) != 1:
            return primary
        word = hits[0]
        if len(self.matches[word]) != 1:
            return primary
        other = next(iter(self.matches[word]))
        if len(self.matches[other]) != 1:
            return primary
        return json.dumps(
            dict(transcript=primary, uncertain_word=word, other_hearing=other),
            ensure_ascii=False,
            separators=(",", ":"),
        )
