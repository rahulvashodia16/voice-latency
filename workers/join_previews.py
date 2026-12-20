"""Optional scheduling of private text from a primary and a local transcript.

Only observed, contiguous words. Never inject the merged request into a
recognizer, matching evidence, conversation history or release permission.
"""

from workers.turn_policy import Planner, completion, identity


def extension(primary, local):
    if not primary or not local or max(len(primary), len(local)) > 4096:
        return None
    if not local.rstrip().endswith("?") or any(c in primary + local for c in "{}[]"):
        return None
    a, b = identity(primary).split(), identity(local).split()
    if not (2 <= len(a) <= 120 and 3 <= len(b) <= 120):
        return None

    def unique(seq, anchor):
        return sum(seq[i : i + len(anchor)] == anchor for i in range(len(seq) - len(anchor) + 1)) == 1

    options = set()
    for width in (1, 2):
        stop = len(b) - width
        k = 0
        while k < min(stop, len(a)) and a[-1 - k] == b[stop - 1 - k]:
            k += 1
        if k < 2 or not unique(a, a[-k:]) or not unique(b, a[-k:]):
            continue
        joined = a + b[stop:]
        if joined != b and 4 <= len(joined) <= 120:
            options.add(" ".join(joined))
    if len(options) == 1:
        text = options.pop()
        if len(text) <= 4096:
            return text
    return None


class JoinedPlanner(Planner):
    """Prioritize a fresh extension over a second reading of a shorter prefix."""

    extended_request = None

    def _worth_starting(self, source, now, n, segment, confidence, strong, state, text):
        if source == "primary" and confidence < 0.30 and now - self._local_at < 0.4:
            if self.latest.get("local", "").startswith(identity(text) + " "):
                return False
        return super()._worth_starting(source, now, n, segment, confidence, strong, state, text)

    def observe(self, text, source, now, **evidence):
        self.extended_request = None
        previous = self._length.get("local", 0)
        before = self.spent
        result = super().observe(text, source, now, **evidence)
        if source != "local" or now - self._primary_at > 0.4 or evidence.get("quiet", 0) >= 80:
            return result
        key = identity(text)
        primary = self._primary_text
        if not primary or primary != self.latest.get("primary") or self.latest.get("local") != key:
            return result

        # Use the private admission slot already allocated to this update.
        # Otherwise keep spacing, two reserved slots and the current budget.
        redirect = bool(result and before < self.spent)
        if redirect or result is None:
            candidate = extension(primary, text)
            if (
                candidate
                and candidate not in self.started
                and completion(candidate + "?") == "direct"
                and self.final(candidate) == candidate
                and before < self.max_drafts - 2
                and (redirect or now - self._last_early >= 0.12)
            ):
                if redirect:
                    del self.started[key]
                    self.voicing.discard(key)
                else:
                    self.spent += 1
                    self._last_early = now
                self.started[candidate] = now
                self.extended_request = candidate
                return candidate, False

        # When both decoders are current, prefer forward progress in the
        # local result to competing earlier revisions. A real pause and
        # primary observations can still start the full original request.
        a, b = primary.split(), key.split()
        extended = len(a) >= 3 and len(b) > len(a) and a[:-1] == b[: len(a) - 1]
        if result or key in self.started:
            if redirect and not extended:
                self.refused(key)
                self.voicing.discard(key)
                return None
            return result
        if (
            self.spent >= self.max_drafts - 2
            or not text.rstrip().endswith((".", "?", "!"))
            or not extended
            or len(b) != len(a) + 1
            or len(b) <= previous
            or completion(text) == "fragment"
            or now - self._last_early < (0.12 if self.spent < 3 else 0.06)
        ):
            return None
        self.spent += 1
        self._last_early = now
        self.started[key] = now
        return key, False
