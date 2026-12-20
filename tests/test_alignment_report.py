"""Accounting checks for paired shadow decisions."""

import unittest

from bench.alignment_report import summarize


def row(frozen, shared, error, exact):
    return dict(
        region="region",
        codec="codec",
        model="candidate",
        valid=True,
        paired=True,
        primary_exact=not error,
        critical_error=error,
        opportunity=error and exact,
        local_critical_error=not exact,
        both_exact=exact,
        either_exact=exact,
        frozen=frozen,
        aligned=False,
        whole=False,
        shared=shared,
        shared_low=False,
    )


class Accounting(unittest.TestCase):
    def test_gains_and_losses_remain_separate(self):
        rows = [
            row(True, False, True, True),
            row(False, True, True, True),
            row(True, True, True, False),
            row(True, False, False, False),
            row(False, True, False, False),
        ]
        group = next(g for g in summarize(rows) if g["policy"] == "shared")
        self.assertEqual(group["flags"], 3)
        for field in (
            "gained_captures",
            "lost_captures",
            "added_alarms",
            "removed_alarms",
            "alternate_fixes_critical",
            "alternate_breaks_critical",
            "confirmed",
            "unverified",
            "false_alarms",
        ):
            self.assertEqual(group[field], 1, field)

    def test_judging_each_model_prevents_reference_selection(self):
        a, b = row(False, True, True, True), row(False, True, True, False)
        a.update(model="a", both_exact=False)
        b.update(model="b", either_exact=True)
        groups = [g for g in summarize([a, b]) if g["policy"] == "shared"]
        self.assertEqual([g["confirmed"] for g in groups], [1, 0])
        self.assertEqual([g["both_exact_error_flags"] for g in groups], [0, 0])
        self.assertEqual([g["either_exact_error_flags"] for g in groups], [1, 1])


if __name__ == "__main__":
    unittest.main()
