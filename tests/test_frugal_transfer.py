"""Opportunity counting, timing and rollback contracts for the follow-up."""

import unittest

from bench.draft_pacing import Offer
from bench.draft_pacing import replay as original
from bench.frugal_transfer import ConfirmFragment, Decoupled, compare, replay, window
from workers.turn_policy import Planner, identity

SHORT = "Where do trains stop at?"
FULL = "Where do trains stop at night?"

FIRST = "Where do trains stop?"
NEXT = "Where do trains stop at night tomorrow?"


class OpportunityTests(unittest.TestCase):
    def fresh(self, cls=Decoupled, cap=8):
        return cls(coordinate=True, max_speech=1, max_drafts=cap)

    def prepare(self, cls=Decoupled, cap=8):
        p = self.fresh(cls, cap)
        self.assertTrue(p.observe(FIRST, "local", 0))
        self.assertIsNone(p.observe(SHORT, "local", 0.2))
        self.assertTrue(p.observe(FULL, "local", 0.4))
        return p

    def test_eligible_deferral_counts_for_phase_only(self):
        p = self.prepare()
        self.assertEqual((2, 3, 0.4), (p.spent, p._pacing_count(), p._last_early))
        self.assertNotIn(p.final(SHORT), p.started)
        self.assertFalse(p.audible_candidate(p.final(SHORT), quiet=100))
        self.assertIsNone(p.observe(NEXT, "local", 0.45))
        self.assertTrue(p.observe(NEXT, "local", 0.49))
        self.assertIsNone(self.prepare(ConfirmFragment).observe(NEXT, "local", 0.49))

    def test_credit_replaced_by_launch_and_restored_on_refusal(self):
        p = self.fresh()
        self.assertIsNone(p.observe(SHORT, "local", 0.1))
        self.assertEqual((0, 1), (p.spent, p._pacing_count()))
        key, _ = p.observe(SHORT, "local", 0.2)
        self.assertEqual((1, 1), (p.spent, p._pacing_count()))
        p.refused(key)
        self.assertEqual((0, 1), (p.spent, p._pacing_count()))
        self.assertTrue(p.observe(SHORT, "primary", 0.21, eager=True))
        self.assertEqual((1, 1), (p.spent, p._pacing_count()))

    def test_nonqualifying_local_does_not_advance_phase(self):
        p = self.fresh()
        self.assertTrue(p.observe(FIRST, "local", 0))
        self.assertIsNone(p.observe(SHORT, "local", 0.03))
        self.assertEqual((1, 1), (p.spent, p._pacing_count()))
        p.resume()
        self.assertIsNone(p.observe(SHORT, "local", 0.5, segment=2))
        self.assertEqual(1, p._pacing_count())

    def test_same_deferred_request_counts_once_after_resume(self):
        p = self.fresh()
        for t in (0.1, 0.4):
            p.resume()
            self.assertIsNone(p.observe(SHORT, "local", t))
        self.assertEqual((0, 1), (p.spent, p._pacing_count()))
        p.resume(split=True)
        self.assertEqual((0, 1), (p.spent, p._pacing_count()))
        self.assertIsNone(p.observe(SHORT, "local", 0.8))
        self.assertEqual((0, 2), (p.spent, p._pacing_count()))

    def test_split_after_real_launch_does_not_double_count(self):
        p = self.fresh()
        self.assertIsNone(p.observe(SHORT, "local", 0.1))
        self.assertTrue(p.observe(SHORT, "local", 0.2))
        p.resume(split=True)
        self.assertEqual((1, 1), (p.spent, p._pacing_count()))

    def test_initial_clock_and_reserved_places_remain_real(self):
        p = self.prepare(cap=4)
        self.assertIsNone(p.observe(NEXT, "local", 0.6))
        self.assertTrue(p.observe(NEXT, "primary", 0.61, eager=True))
        self.assertEqual(3, p.spent)

    def test_primary_progress_keeps_original_short_local_hold(self):
        p = self.prepare()
        p.observe("Where do", "primary", 0.43)
        self.assertIsNone(p.observe("Where do trains go?", "local", 0.5))

    def test_credits_are_bounded(self):
        p = self.fresh()
        for n in range(10):
            self.assertIsNone(p.observe(f"Where do {n} trains stop at?", "local", 0.2 * n))
        self.assertEqual((0, 3, 3), (p.spent, p._pacing_count(), len(p._deferred)))


def test_counting_intents_does_not_change_any_decision():
    turns = [
        Offer(150, "local", SHORT, segment=6),
        Offer(450, "local", FULL, segment=7),
        Offer(550, "end", FULL),
    ]
    for policy in (Planner, ConfirmFragment, Decoupled):
        for lane in (0, 350, 800):
            result, intents = replay(turns, policy, 8, lane)
            assert result == original(turns, policy, 8, lane)
            assert result.request == identity(FULL) and intents >= 0
    rows, _ = compare(1, {("arm", "worker", 1): (turns, identity(FULL), 2, 450)}, 8, 350, False)
    assert all(r["measured"] == 1 for r in rows)
    assert rows[0]["candidate_starts"] < rows[0]["control_starts"]
    assert rows[0]["later"] == 0 and rows[0]["time_agrees_10ms"] == 1


def test_hints_and_missing_transcripts_have_no_assumed_timing():
    events = [
        dict(event="selection", ns=11, text=FULL, hint=True),
        dict(event="final", ns=20, text=FULL),
    ]
    assert window(events, 10, 20, 15) == "ambiguous_final"
    assert window(events, 10, 21, 15) == "logged_hint"
    events[0]["hint"] = False
    sample = window(events, 10, 21, 15)
    assert sample[2:] == (0, None)
