"""Offline, advisory comparison of three complete, independent decodes.

Only flags leave the comparison. The two local models must be distinct and
cover the primary utterance. They can still have highly correlated errors.
"""

from dataclasses import dataclass

from bench.protected_shadow import _LABELS, LOW, _confidence, _letter, _quantity, _tokens


@dataclass(frozen=True)
class Screen:
    single: tuple[bool, bool] = (False, False)
    whole: bool = False
    shared: bool = False
    shared_low: bool = False


def _align(a, b):
    """Minimum edit distance, then most exact matches. Abstain on ambiguous anchors.

    Multiple paths through changed words are harmless if every path leaves the
    same matched positions. A repeated word can make those positions ambiguous.
    """
    previous = [(j, 0, ()) for j in range(len(b) + 1)]
    for i, x in enumerate(a):
        row = [(i + 1, 0, ())]
        for j, y in enumerate(b):
            d, m, path = previous[j]
            if x == y:
                diag = d, m - 1, path + ((i, j),) if path is not None else None
            else:
                diag = d + 1, m, path
            candidates = [diag]
            for d, m, path in (previous[j + 1], row[j]):
                candidates.append((d + 1, m, path))
            best = min(c[:2] for c in candidates)
            paths = [c[2] for c in candidates if c[:2] == best]
            row.append((*best, paths[0] if all(p == paths[0] for p in paths) else None))
        previous = row
    return previous[-1][2]


def _protected(word):
    return word in _LABELS or _quantity(word) or (_letter(word) and word not in {"a", "i"})


@dataclass(frozen=True)
class _Edit:
    start: int
    stop: int
    added: bool
    token: str
    low: bool


@dataclass(frozen=True)
class _Reading:
    strong: bool = False
    edits: tuple[_Edit, ...] = ()


def _reading(a, ai, b, bi, scores, count):
    """Map short regions of disagreement to closed primary token boundaries."""
    if not a or not b or a == b or max(len(a), len(b)) > 120:
        return _Reading()
    matches = _align(a, b)
    if not matches:
        return _Reading()
    left = right = 0
    changed_a, changed_b = set(), set()
    edits = []
    blocks = 0
    for i, j in (*matches, (len(a), len(b))):
        if left < i or right < j:
            blocks += 1
            changed_a.update(ai[left:i])
            changed_b.update(bi[right:j])
            if blocks > 2 or max(len(changed_a), len(changed_b)) > 3:
                return _Reading()
            score = _confidence(scores, count, ai[left:i])
            low = score is not None and score < LOW
            added = [w for w in b[right:j] if _protected(w)]
            # A shared absence alone is insufficient if the alternatives
            # propose competing protected words in the disputed region.
            if added:
                edits.extend(_Edit(left, i, True, w, low) for w in added)
            else:
                edits.extend(
                    _Edit(k, k + 1, False, a[k], low) for k in range(left, i) if _protected(a[k])
                )
        left, right = i + 1, j + 1
    if not edits:
        return _Reading()
    # Independent raw positions only. One expanded number is still one anchor.
    anchors = [(ai[i], bi[j]) for i, j in matches if ai[i] not in changed_a and bi[j] not in changed_b]
    shared = min(len({x for x, _ in anchors}), len({y for _, y in anchors}))
    coverage = max(len(set(ai)), len(set(bi)))
    strong = shared >= 3 and 2 * shared >= coverage
    adjacent = any((x + 1, y + 1) in anchors for x, y in anchors)
    if not strong and not adjacent:
        return _Reading()
    return _Reading(strong, tuple(edits))


def _corroborates(x, y):
    if x.added != y.added or x.token != y.token:
        return False
    # Substitutions must overlap. An insertion is a point on the primary
    # boundary, which can be inside or at the end of the other edited phrase.
    start, stop = max(x.start, y.start), min(x.stop, y.stop)
    if x.start == x.stop or y.start == y.stop:
        return start <= stop
    return start < stop


def screen(primary, first, second, scores=(), *, complete=False):
    """Test wider alignment and two levels of corroboration. Never choose text."""
    if not complete or not primary or max(map(len, (primary, first, second))) > 4096:
        return Screen()
    a, ai = _tokens(primary)
    b, bi = _tokens(first)
    c, ci = _tokens(second)
    count = len(primary.split())
    x = _reading(a, ai, b, bi, scores, count)
    y = _reading(a, ai, c, ci, scores, count)
    common = [(i, j) for i in x.edits for j in y.edits if _corroborates(i, j)]
    low = any(i.low and j.low for i, j in common)
    # Weak alignment needs both a low primary score and the same complete
    # alternate hearing. Missing or unaligned scores cannot relax this rule.
    shared = bool(common) and ((x.strong and y.strong) or (b == c and low))
    return Screen(
        single=(x.strong, y.strong),
        whole=shared and b == c,
        shared=shared,
        shared_low=shared and low,
    )
