"""Synthetic examples unrelated to the development requests."""

import unittest
from itertools import product

from bench.protected_alignment import Screen, _align, screen


def check(primary, first, second, scores=()):
    result = screen(primary, first, second, scores, complete=True)
    reverse = screen(primary, second, first, scores, complete=True)
    if result != Screen(reverse.single[::-1], reverse.whole, reverse.shared, reverse.shared_low):
        raise AssertionError("Local-model order changed the joint evidence")
    return result


class Alignment(unittest.TestCase):
    def test_anchor_ties_abstain(self):
        self.assertIsNone(_align(["two", "two"], ["two"]))
        self.assertEqual(_align(["red", "cab"], ["blue", "fast", "cab"]), ((1, 2),))
        p = "please give her two two fresh pens"
        a = "please give her two fresh pens"
        self.assertEqual(check(p, a, a), Screen())

    def test_exhaustive_short_alignment(self):
        # Enumerate every alignment of short repeated sequences, independently
        # of the dynamic program's choice of paths.
        def paths(a, b, i=0, j=0):
            if i == len(a) or j == len(b):
                yield len(a) - i + len(b) - j, ()
                return
            for cost, path in paths(a, b, i + 1, j + 1):
                if a[i] == b[j]:
                    yield cost, ((i, j),) + path
                else:
                    yield cost + 1, path
            for next_i, next_j in ((i + 1, j), (i, j + 1)):
                for cost, path in paths(a, b, next_i, next_j):
                    yield cost + 1, path

        words = [row for n in range(4) for row in product(("left", "right"), repeat=n)]
        for a, b in product(words, repeat=2):
            choices = list(paths(a, b))
            best = min((cost, -len(path)) for cost, path in choices)
            winners = {path for cost, path in choices if (cost, -len(path)) == best}
            self.assertEqual(_align(a, b), winners.pop() if len(winners) == 1 else None)

    def test_no_open_window_or_missing_stream(self):
        p = "we need to keep the blue boxes"
        a = "we need to remove the blue boxes"
        self.assertEqual(screen(p, a, a), Screen())
        self.assertEqual(check("", a, a), Screen())
        self.assertEqual(check(p, a, ""), Screen((True, False)))
        self.assertEqual(check(p, a, p), Screen((True, False)))
        self.assertEqual(check(p, a, "x" * 4097), Screen())
        self.assertEqual(check("cat " * 121, a, a), Screen())

    def test_distinct_protected_phrases(self):
        for old, new in [
            ("sorting out", "cancel all"),
            ("made by", "minus two"),
            ("is now", "is not"),
            ("was always", "was never"),
            ("stood up", "stop now"),
            ("pass through", "before noon"),
        ]:
            with self.subTest(old=old, new=new):
                primary = f"the last request {old} the red box"
                local = f"the last request {new} the red box"
                self.assertTrue(check(primary, local, local).whole)
                self.assertTrue(check(local, primary, primary).whole)

    def test_phrase_support_does_not_require_identical_utterances(self):
        primary = "could we keep the faded folder open"
        first = "could we delete the faded folder open"
        second = "can we delete the faded folder open"
        result = check(primary, first, second)
        self.assertEqual(result, Screen((True, True), False, True, False))

    def test_align_missing_word_at_primary_gap(self):
        p = "please deliver the bags this evening"
        a = "please deliver all four bags this evening"
        b = "please deliver the four bags this evening"
        self.assertEqual(check(p, a, b), Screen((True, True), False, True, False))
        self.assertFalse(check(p, a, b, [0.10] * len(p.split())).shared_low)

    def test_same_word_different_position_is_not_support(self):
        p = "please fetch the keys and return the book now"
        a = "please do not fetch the keys and return the book now"
        b = "please fetch the keys and do not return the book now"
        self.assertEqual(check(p, a, b), Screen((True, True)))

    def test_different_actions_do_not_corroborate_each_other(self):
        p = "please keep the red notebook here"
        a = "please remove the red notebook here"
        b = "please send the red notebook here"
        self.assertEqual(check(p, a, b), Screen((True, True)))

    def test_adjacent_lower_scoring_word_is_not_evidence(self):
        p = "the driver should never take that road"
        a = "the driver should always take that road"
        result = check(p, a, a, [0.99, 0.99, 0.20, 0.99, 0.99, 0.99, 0.99])
        self.assertEqual(result, Screen((True, True), True, True, False))

    def test_weak_alignment_needs_whole_agreement_and_score(self):
        p = "yellow winter coats sold yesterday"
        a = "remove all wool jackets yesterday"
        b = "cancel every order sold yesterday"
        c = "cancel some items sold yesterday"
        self.assertEqual(check(p, a, a, [0.3] * 5), Screen())
        self.assertEqual(check(p, b, b), Screen())
        self.assertEqual(check(p, b, b, [0.90] * 5), Screen())
        self.assertEqual(check(p, b, c, [0.3] * 5), Screen())
        self.assertEqual(check(p, b, b, [0.3] * 5), Screen((False, False), True, True, True))

    def test_normalization_and_bounded_context(self):
        pairs = [
            ("we can't lift 27 crates today", "we can not lift twenty seven crates today"),
            ("take the green book from here", "take a green book from here"),
            ("near the old park on Friday", "near the bright park on Sunday"),
            ("66 turn 41", "66 turn 51"),
            ("we need five small dark crates today", "they need four small blue crates today"),
            ("we must keep this account open", "we must keep this account open"),
        ]
        for p, a in pairs:
            with self.subTest(p=p, a=a):
                self.assertEqual(check(p, a, a), Screen())

    def test_low_threshold_and_malformed_scores(self):
        p = "they want to pay the second driver"
        a = "they want to hold the second driver"
        for bad in ([], [0.1], [None] * 7, [False] * 7, [float("nan")] * 7, [0.90] * 7):
            result = check(p, a, a, bad)
            self.assertTrue(result.shared)
            self.assertFalse(result.shared_low)
        self.assertTrue(check(p, a, a, [0.45] * 7).shared_low)


if __name__ == "__main__":
    unittest.main()
