"""Regression checks for draft spending and a rejected launch."""

import unittest

from workers.turn_policy import Planner


class PacingTests(unittest.TestCase):
    def setUp(self):
        self.planner = Planner(coordinate=True, max_speech=1)

    def test_first_four_word_request_succeeds_with_or_without_primary(self):
        for primary in ("", "Where do"):
            p = Planner(coordinate=True)
            if primary:
                p.observe(primary, "primary", 0)
            self.assertTrue(p.observe("Where do tickets expire?", "local", 0.01))
            self.assertEqual(1, p.spent)

    def test_short_revisions_leave_capacity_while_primary_progresses(self):
        p = self.planner
        p.observe("Where do", "primary", 0)
        self.assertTrue(p.observe("Where do people stop?", "local", 0.01))
        self.assertIsNone(p.observe("Where do trains stop?", "local", 0.19))
        self.assertEqual(1, p.spent)
        self.assertTrue(p.observe("Where do trains stop at night?", "local", 0.22))
        self.assertEqual(2, p.spent)

    def test_no_primary_for_seconds_does_not_throttle_short_followup(self):
        p = self.planner
        self.assertTrue(p.observe("Where do people stop?", "local", 2.0))
        self.assertTrue(p.observe("Where do trains stop?", "local", 2.16))

    def test_rechecks_do_not_mask_a_stalled_primary(self):
        p = self.planner
        p.observe("Where do", "primary", 0)
        self.assertTrue(p.observe("Where do people stop?", "local", 1.9))
        p.observe("Where do?", "primary", 2.01)
        self.assertTrue(p.observe("Where do trains stop?", "local", 2.06))

    def test_eager_and_quiet_bypass_pacing(self):
        for flag in (dict(eager=True), dict(quiet=80)):
            p = Planner(coordinate=True)
            p.observe("Where do", "primary", 0)
            self.assertTrue(p.observe("Where do people stop?", "local", 0.01))
            self.assertTrue(p.observe("Where do trains stop?", "local", 0.05, **flag))

    def test_new_context_after_primary_has_shorter_delay_but_no_voice_authority(self):
        p = self.planner
        self.assertTrue(p.observe("Where do the trains stop", "primary", 0, confidence=0.20))
        local = "Where do the trains stop tonight?"
        self.assertIsNone(p.observe(local, "local", 0.04))
        request, voice = p.observe(local, "local", 0.09)
        self.assertTrue(voice)
        self.assertFalse(p.audible_candidate(request))
        self.assertNotEqual(request, p.final("Where do the trains stop tomorrow?"))

    def test_split_resets_primary_progress_and_preserves_quota(self):
        p = self.planner
        p.observe("Where do", "primary", 0)
        p.observe("Where do people stop?", "local", 0.01)
        p.resume(split=True)
        self.assertTrue(p.observe("Where do trains stop?", "local", 0.18))
        self.assertEqual(2, p.spent)

    def test_late_correction_remains_eligible(self):
        p = Planner(coordinate=True, max_drafts=4)
        self.assertTrue(p.observe("Are my tickets valid?", "local", 0))
        self.assertTrue(p.observe("Are my tickets valid in June?", "local", 0.21))
        self.assertIsNone(p.observe("Are my tickets valid in July?", "local", 0.42))
        corrected = "Are my tickets valid in December?"
        self.assertTrue(p.observe(corrected, "primary", 0.44, eager=True))
        self.assertIn(p.final(corrected), p.started)


class RefusalTests(unittest.TestCase):
    def test_rejected_preview_does_not_hold_the_pacing_clock(self):
        p = Planner(coordinate=True)
        text = "Would you open the door?"
        key, _ = p.observe(text, "local", 1)
        p.refused(key)
        self.assertEqual(p.spent, 0)
        self.assertTrue(p.observe(text, "local", 1.02))
        self.assertEqual(p.spent, 1)

    def test_prior_admitted_preview_still_controls_pacing(self):
        p = Planner(coordinate=True)
        first = "Would you open the door?"
        second = "Would you open the door outside?"
        third = "Would you open the door outside today?"
        p.observe(first, "local", 0)
        key, _ = p.observe(second, "primary", 0.06, eager=True)
        p.refused(key)
        self.assertIsNone(p.observe(third, "local", 0.08))
        self.assertTrue(p.observe(third, "local", 0.13))
        self.assertEqual(p.spent, 2)
