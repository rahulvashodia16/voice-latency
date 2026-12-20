"""English transcript disagreements for offline observation only.

Compare independent recognizers covering the same utterance. No state, caller
metadata, references, replacement text, prompt changes or endpoint decisions.
"""

import re
from dataclasses import dataclass

ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "zero ten twenty thirty forty fifty sixty seventy eighty ninety".split()

_QUANTITY = frozenset(ONES + TENS) | frozenset(
    "hundred thousand million billion trillion half quarter dozen double triple point".split()
)
_CLASSES = {
    "negation": "no not never none neither nor without nothing nobody nowhere",
    "polarity": "yes yeah nope true false right wrong positive negative allowed forbidden required prohibited",
    "correction": "rather instead actually meant sorry correction",
    "action": (
        "set get give send use replace remove keep buy sell cancel start stop change add subtract "
        "reduce move reserve delete confirm return order book switch write read go approve reject "
        "accept decline undo hold wait continue resume open close increase decrease pay transfer"
    ),
    "operator": "plus minus times multiplied divided over before after past per above below under between",
    "unit": (
        "percent dollar dollars cent cents pound pounds euro euros rupee rupees gram grams kilogram "
        "kilograms milligram milligrams liter liters litre litres meter meters metre metres mile miles "
        "second seconds minute minutes hour hours day days week weeks month months year years"
    ),
}
_LABELS = {word: kind for kind, words in _CLASSES.items() for word in words.split()}
_WORD = re.compile(r"\d+(?:\.\d+)?|\w+(?:'\w+)*|[%+−]|(?<!\w)-(?=\d)")
_SIGNS = {"+": "plus", "-": "minus", "−": "minus", "%": "percent"}
LOW = 0.90  # Descriptive slice, not a calibrated probability of error.


def digits(word):
    """Match decoder_screen's short integer convention. Keep leading zeroes."""
    if not (word.isascii() and word.isdigit() and len(word) <= 3):
        return [word]
    n = int(word)
    if word.startswith("0"):
        return [ONES[int(d)] for d in word]
    if n < 20:
        return [ONES[n]]
    base = [TENS[n // 10]] if n < 100 else [ONES[n // 100], "hundred"]
    rest = n % (10 if n < 100 else 100)
    return base + (digits(str(rest)) if rest else [])


def _expand(word):
    if word in _SIGNS:
        return [_SIGNS[word]]
    if word == "cannot":
        return ["can", "not"]
    if word.endswith("n't") and len(word) > 3:
        root = word[:-3]
        return [{"ca": "can", "wo": "will", "sha": "shall"}.get(root, root), "not"]
    if word.isascii() and "." in word:
        a, b = word.split(".")
        return digits(a) + ["point"] + [ONES[int(d)] for d in b]
    return digits(word)


def _tokens(text):
    """Carry original whitespace positions through number/contraction expansion."""
    words, positions = [], []
    for i, raw in enumerate(text.casefold().replace("’", "'").split()):
        for word in _WORD.findall(raw):
            for token in _expand(word):
                words.append(token)
                positions.append(i)
    return words, positions


def normalized(text):
    return _tokens(text)[0]


def _quantity(word):
    return word in _QUANTITY or word.isdigit()


def _letter(word):
    return len(word) == 1 and word.isascii() and word.isalpha()


def _kind(a, b):
    both = a + b
    if max(len(a), len(b)) > 3:
        return None
    if all(_quantity(w) for w in both):
        return "quantity"
    for number, letter in ((a, b), (b, a)):
        if number and all(map(_quantity, number)) and len(letter) == 1 and _letter(letter[0]):
            return "quantity_letter"
    if max(len(a), len(b)) > 1:
        return None  # No mixed multiword changes.
    if any(map(_quantity, both)):
        return "quantity"
    for word in both:
        if word in _LABELS:
            return _LABELS[word]
    if any(_letter(w) and w not in {"a", "i"} for w in both):
        return "letter"
    return None


@dataclass(frozen=True)
class Flag:
    kind: str
    confidence: float | None

    @property
    def low(self):
        return self.confidence is not None and self.confidence < LOW


def _confidence(scores, count, positions):
    if len(scores) != count or not positions:
        return None
    values = [scores[i] for i in set(positions)]
    if any(type(v) not in (int, float) or not 0 <= v <= 1 for v in values):
        return None
    return min(values)


def detect(primary, secondary, scores=(), *, complete=False):
    """Flag a single protected span with strong, otherwise identical context.

    Scores correspond to the primary whitespace words. Omitted words have no
    confidence. Only assert complete if both transcripts cover a closed window.
    """
    if max(len(primary), len(secondary)) > 4096:
        return None
    a, ai = _tokens(primary)
    b, bi = _tokens(secondary)
    if a == b or not a or not b or max(len(a), len(b)) > 120:
        return None
    left = 0
    while left < min(len(a), len(b)) and a[left] == b[left]:
        left += 1
    i, j = len(a), len(b)
    while i > left and j > left and a[i - 1] == b[j - 1]:
        i -= 1
        j -= 1
    # A split numeral or contraction must not supply its own boundary.
    edge, counts = False, []
    for pos, end in ((ai, i), (bi, j)):
        disputed = set(pos[left:end])
        before = set(pos[:left]) - disputed
        after = set(pos[end:]) - disputed
        if not before or not after:
            edge = True
        counts.append(len(before | after))
    if (edge and not complete) or min(counts) < (4 if edge else 3):
        return None
    kind = _kind(a[left:i], b[left:j])
    if kind:
        return Flag(kind, _confidence(scores, len(primary.split()), ai[left:i]))
    return None
