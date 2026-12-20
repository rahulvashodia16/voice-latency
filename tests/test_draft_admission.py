"""Private work eligibility without release or selection authority."""

from unittest import TestCase

from bench.draft_admission import Corroborated, SkipAndConfirm, SkipPrefix, compare
from bench.draft_pacing import Offer
from workers.turn_policy import identity

BASE = "How long is the North"
EXTENDED = BASE + " trail?"


class AdmissionTests(TestCase):
    def test_exact_prefix_skip_only_when_recent_and_weak(self):
        for gap, strength, expected in ((0.2, 0.1, False), (0.41, 0.1, True), (0.2, 0.3, True)):
            p = SkipPrefix(coordinate=True)
            self.assertIsNotNone(p.observe(EXTENDED, "local", 1))
            self.assertEqual(expected, bool(p.observe(BASE, "primary", 1 + gap, confidence=strength)))
            self.assertEqual(identity(BASE), p.final(BASE))

    def test_substring_is_not_a_word(self):
        p = SkipPrefix(coordinate=True)
        p.observe("How long is the Northern route?", "local", 1)
        self.assertTrue(p.observe(BASE, "primary", 1.2, confidence=0.1))

    def test_eager_always_wins(self):
        p = SkipPrefix(coordinate=True)
        p.observe(EXTENDED, "local", 1.0)
        self.assertTrue(p.observe(BASE, "primary", 1.05, eager=True))

    def near_limit(self, cls=Corroborated):
        p = cls(coordinate=True)
        p.spent = p.max_drafts - 2
        self.assertIsNone(p.observe(BASE, "primary", 1.0))
        return p

    def test_one_extra_request_has_no_audio_or_classification_authority(self):
        for cls in (Corroborated, SkipAndConfirm):
            p = self.near_limit(cls)
            key, voice = p.observe(EXTENDED, "local", 1.2, segment=6)
            self.assertEqual(identity(EXTENDED), key)
            self.assertFalse(voice)
            self.assertFalse(p.audible_candidate(key, quiet=500))
            self.assertEqual(p.max_drafts - 1, p.spent)
            self.assertIsNone(p.observe("When will a bus arrive?", "local", 1.5, segment=5))
            correction = "When does the South trail close?"
            self.assertTrue(p.observe(correction, "primary", 2.0, eager=True))
            self.assertEqual(p.max_drafts, p.spent)
            self.assertEqual(identity(correction), p.final(correction))
            self.assertEqual(identity("It is not a hike."), p.final("It is not a hike."))

    def test_age_segment_and_identity(self):
        for text, time, segment in [
            ("How long is the South trail?", 1.2, 6),
            (BASE + " access road?", 1.2, 7),
            (EXTENDED, 1.41, 6),
            (EXTENDED, 1.2, 2),
            (EXTENDED[:-1], 1.2, 6),
            (BASE + " and?", 1.2, 6),
        ]:
            p = self.near_limit()
            self.assertIsNone(p.observe(text, "local", time, segment=segment))
            self.assertEqual(p.max_drafts - 2, p.spent)

    def test_rollback_capacity(self):
        p = self.near_limit()
        req, _ = p.observe(EXTENDED, "local", 1.1, segment=6)
        p.refused(req)
        self.assertTrue(p.observe(EXTENDED, "local", 1.12, segment=6))

    def test_simulated_no_pressure(self):
        stream = [
            Offer(-155, "local", EXTENDED, segment=6),
            Offer(-20, "primary", BASE, confidence=0.11, segment=5),
            Offer(201, "end", EXTENDED),
        ]
        rows, changes = compare({("abc", "worker", 1): (stream, identity(EXTENDED))}, 8, 350)
        self.assertEqual({1}, {r["before_end"] for r in rows})
        self.assertGreater(rows[0]["starts"], rows[1]["starts"])
        self.assertEqual("skip", changes[0]["policy"])
        with self.assertRaises(ValueError):
            compare({("abc", "worker", 1): (stream, "unrelated")}, 8, 350)
