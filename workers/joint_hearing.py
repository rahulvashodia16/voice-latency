"""Represent independent uncertainty about a name and one other word.

The primary transcript remains the exact selection and validation key. Only a
confirmed answer writer sees the paired names and the local word alternative.
"""

import json
import re

from workers.answer import disputed_word
from workers.turn_policy import _content


def second_gap(sounds, notes, primary, request):
    """Keep both observations if the lexical disagreement is at a separate slot.

    The caller never supplies an option list. Reconstruct the spelling pair
    independently from this call's trusted pronunciation index and current notes.
    Do not parse a caller-provided string as an evidence packet.
    """
    if not sounds or not notes or request == primary or any(c in primary for c in "[]{}"):
        return None
    try:
        observed = json.loads(request)
    except (ValueError, TypeError):
        return None
    if not isinstance(observed, dict) or set(observed) != {
        "transcript",
        "uncertain_word",
        "other_hearing",
    }:
        return None
    if observed["transcript"] != primary:
        return None
    word, other = observed["uncertain_word"], observed["other_hearing"]
    if not all(
        isinstance(s, str) and len(s) <= 64 and s.isascii() and _content(s.casefold())
        for s in (word, other)
    ):
        return None
    same_sound = sounds.request(primary)
    gap = disputed_word(notes, primary, same_sound)
    if gap is None:
        return None
    names = json.loads(same_sound)
    if {word.casefold(), other.casefold()} & {names["uncertain_word"], names["other_hearing"]}:
        return None
    pattern = r"(?<![\w'’-]){}(?![\w'’-])"
    if len(re.findall(pattern.format(re.escape(word)), primary, re.I)) != 1 or re.search(
        pattern.format(re.escape(other)), primary, re.I
    ):
        return None
    # Reuse the ordinary hearing packet. Only the independently verified
    # name slot changes. The shadow text never replaces the primary reading.
    return json.dumps(
        dict(transcript=gap, uncertain_word=word, other_hearing=other),
        ensure_ascii=False,
        separators=(",", ":"),
    )
