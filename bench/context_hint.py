"""Offline shadow experiment. Standard library only. This is NOT a correction function.

Call extract(primary, notes, previews, *, existing_hint=False) with an explicit bool,
a fixed ordinary paragraph and chronological local readings in the CURRENT segment.
No script, expected answers, timing, results or other turns belong in the inputs.
Token offsets count whitespace-separated words in the exact primary string.
"""

import re

# English protected words from workers/turn_policy.py, frozen with this module.
_PROTECTED = frozenset(
    """
 above accept actually add after afternoon all any approve april august before below
between billion can cancel cannot cant cent change close coin continue correction cost
could couple date day december decimal decline decrease delete dollar double dozen
duration each early eight eighteen eighth eighty eleven euro evening every false far
february few fewer fifteen fifth fifty first five foot forty four fourteen fourth friday
from gram half have her here hers higher him his hold hour how hundred inch increase
instead into january july june keep kilogram kilometer kilometre large larger last late
least left less liter litre lower march may meter metre midnight might mile milligram
milliliter millilitre million mine minus minute monday month more morning most must near
need negative neither never new next night nine nineteen ninety ninth no none noon nope
nor not nothing november now october old one only open ounce our ours over percent plus
point positive pound previous price quarter reject remove resume right rupee saturday
second send september seven seventeen seventh seventy shall she should since single six
sixteen sixth sixty small smaller soon sorry start stop sunday ten tenth than that their
theirs them then there they third thirteen thirty this thousand three thursday time today
tomorrow total trillion triple true tuesday twelve twenty two under undo until wait
wednesday week what when where which who whom whose why will with without would wrong yard
yeah year yes yesterday you your yours zero
""".split()
)

# Generic stop words and action vocabulary. A limited English filter, not an intent parser.
_EXTRA = frozenset(
    """
allow forbid begin finish discontinue issue charge pay book buy sell return exchange
deliver ship transfer set switch update reduce raise move replace fix amend correct
revise mean meant choose select pick want prefer authorize request order reserve unlock
grant revoke admit approved denied prohibition limit rule required obligation fee fare money
deposit refund code password personal number account address pin minutes earlier later same
different alternate except if but or either unless both some another maximum minimum exact
roughly twice once per less lower higher away back change enable disable take give perform
sign accept purchase submit reply write read call consent refuse record text increase
send forward action contact remove add save restore renew reset erase ignore disregard
""".split()
)

_GLUE = frozenset("a an the and of for to at on in by".split())
_STOP = frozenset(
    """
i me he she it its as so be do does am is are was were been being has had get make let
say tell ask show bring please go do be did our about way use uses other than just
us we my an also same such much like all on or up can you any help details ok out
from what whose who how where which these those there here name available more very
things would should will this but if has see via then thing much many really near
""".split()
)
_REPAIR = re.compile(
    r"\b(?:sorry|actually|(?:i|we)\s+mean(?:t)?|instead|rather|changed?|replace|"
    r"correction|corrections|corrected|cancel|never|no|not|wrong|except|undo|"
    r"ignore|forget|spell(?:ed|t|ing)?|spelt|letters?|initials?|hyphen|apostrophe)\b"
    r"|n['’]t\b",
    re.I,
)
_INVALID = re.compile(r"[\[\]{}<>^|:;\\\n\r/\x00-\x08]")
_WORD = re.compile(r"[a-zA-Z]{1,48}")
_DOTTED = re.compile(r"(?:[A-Za-z]\.){1,4}[A-Za-z]")
_SINGLE = re.compile(r"[A-Z]")
_ACRO = re.compile(r"[A-Z]{2,5}")
_NOTE = re.compile(
    r"(?<![\w'’-])(?:[A-Za-z]\.){1,4}[A-Za-z](?![\w'’-])|(?<![\w'’-])[A-Za-z]{1,48}(?![\w'’-])"
)
_PUNCT = '.,!?;:()”“"…'


def _clean(word):
    word = word.strip(_PUNCT)
    return word.replace(".", "").upper() if _DOTTED.fullmatch(word) else word


def _index(notes):
    terms = {}
    for raw in _NOTE.findall(notes):
        word = _clean(raw)
        terms.setdefault(word.lower(), set()).add(word)
    return terms


def _tokens(text, terms):
    """Preserve original indexes even when spelling out letters in the ASR."""
    seq = [_clean(x) for x in text.split()]
    out = []
    i = 0
    while i < len(seq):
        j = i
        while j < len(seq) and _SINGLE.fullmatch(seq[j]):
            j += 1
        if 2 <= j - i <= 5:
            letters = "".join(seq[i:j])
            if letters in terms.get(letters.lower(), ()):
                out.append((i, j, letters))
                i = j
                continue
        out.append((i, i + 1, seq[i]))
        i += 1
    return out


def _veto(w):
    k = w.lower()
    stems = {k, k.removesuffix("s"), k.removesuffix("es")}
    if k.endswith(("ed", "ing")):
        root = k[:-2] if k.endswith("ed") else k[:-3]
        stems.update((root, root + "e"))
    return bool(stems & (_PROTECTED | _EXTRA)) or k.endswith(("teen", "ieth"))


def _span(words, terms, *, local):
    """Return content words and exactly supported note forms. Reject unsafe spans."""
    found = []
    content = []
    for w in words:
        k = w.lower()
        if not _WORD.fullmatch(w) or _veto(w):
            return None
        if k in _GLUE:
            continue
        # A function word can be part of a fused primary span. It cannot be the term.
        if k in _STOP:
            continue
        forms = terms.get(k, set())
        acronyms = {f for f in forms if _ACRO.fullmatch(f)}
        if len(k) < 3 and not acronyms:
            return None
        content.append(k)
        if not forms:
            continue
        if not local:
            return None  # Competing reading also grounded in these notes.
        if acronyms:
            if forms != acronyms:
                return None
            form = next(iter(acronyms))
            found.append((form, "initialism"))
        else:
            found.append((min(forms, key=lambda t: (t != w, t)), "word"))
    return content, found


def _offer(primary, local, terms):
    if _INVALID.search(local) or _REPAIR.search(local):
        return None
    x, y = _tokens(primary, terms), _tokens(local, terms)
    if not (2 <= len(x) <= 100 and 2 <= len(y) <= 100):
        return None
    a = [w[2].lower() for w in x]
    b = [w[2].lower() for w in y]
    n = min(len(a), len(b))
    left = right = 0
    while left < n and a[left] == b[left]:
        left += 1
    while right < n - left and a[-1 - right] == b[-1 - right]:
        right += 1
    old = x[left : len(x) - right]
    new = y[left : len(y) - right]
    if not (1 <= len(old) <= 4 and 1 <= len(new) <= 4):
        return None
    if left and not a[left - 1]:
        return None
    before = _span([v[2] for v in old], terms, local=False)
    after = _span([v[2] for v in new], terms, local=True)
    if not before or not after or not before[0] or len(after[1]) != 1:
        return None
    term, kind = after[1][0]
    if term.lower() in a or b.count(term.lower()) != 1:
        return None
    if any(s.startswith(term.lower()) or term.lower().startswith(s) for s in before[0]):
        return None
    # A disputed opening needs lexical right context. A disputed ending needs
    # an explicit closing cue in the preview and three unchanged words.
    if right:
        if not _WORD.fullmatch(a[-right]):
            return None
        if left + right < 2:
            if not (len(a[-1]) >= 4 and a[-1] not in _GLUE and a[-1] not in _STOP):
                return None
    elif left < 3 or not local.rstrip().endswith((".", "?", "!")):
        return None
    return dict(start=old[0][0], stop=old[-1][1], note_term=term, kind=kind)


def extract(primary, notes, previews, *, existing_hint):
    """Return None or one uncertain note term for a primary span. End offset exclusive.

    This is evidence of a possible subject. Never substitute it, use it as a
    fact from the caller or give it authority over a choice, value or action.
    """
    if existing_hint is not False or not isinstance(primary, str) or not isinstance(notes, str):
        return None
    if not 1 <= len(primary) <= 1024 or not 1 <= len(notes) <= 8192:
        return None
    if _INVALID.search(primary) or _REPAIR.search(primary):
        return None
    if not isinstance(previews, (list, tuple)) or not previews:
        return None
    local = previews[-6:]
    if not all(isinstance(s, str) and 1 <= len(s) <= 1024 for s in local):
        return None
    terms = _index(notes)
    choice = _offer(primary, local[-1], terms)
    if not choice:
        return None
    for text in local[:-1]:
        previous = _offer(primary, text, terms)
        if previous and previous != choice:
            return None
    return choice
