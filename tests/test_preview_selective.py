"""Only constructed audio, local fakes and immutable source text. No model or IPC."""

import io
import json
import threading
import unittest
from copy import deepcopy
from unittest.mock import patch

import numpy as np

from bench import preview_selective as gate
from workers import recognize

CLAUSE = "The harbour opens at sunrise."
TAGS = ["Determiner", "Noun", "Verb", "Preposition"]
READS = [(i + 1) * 32_000_000 for i in range(40)]


def example(tag=lambda _: TAGS):
    g = gate.Gate(tag, READS, lambda: READS[15] + 1)
    g.start(1)
    return g


def syntax(g, text=CLAUSE, sample=11 * 512):
    g.finish(g.offer(1, sample, True), text)
    return g.wait(16 * 512, 192, False)


class TestGate(unittest.TestCase):
    def test_supported_clause_and_hold_lifetime(self):
        g = example()
        self.assertEqual(syntax(g), 560)
        self.assertEqual(g.wait(27 * 512, 544, False), 560)
        self.assertEqual(g.wait(28 * 512, 576, False), 560)
        self.assertEqual(g.rows[0]["outcome"], "expired")
        self.assertIsNone(g.hold)
        g.start(2)
        self.assertEqual(g.wait(38 * 512, 184, False), 176)
        self.assertEqual(g.rows[-1]["reason"], "no_tail")

    def test_unsupported_syntax_never_delays(self):
        for tags, text in [
            (TAGS, "Which shirt fits the child?"),
            (TAGS, "What time is the flight."),
            (TAGS, "Three options left."),
            (TAGS, "There is another option"),
            (TAGS, "A parcel is here. Send a driver."),
            (TAGS, "Ready? I know where it is."),
            (TAGS, ""),
            (TAGS, "a " * 800 + "only."),
            ([], CLAUSE),
            (["Noun", "Verb", "Unknown"], CLAUSE),
            (["Verb", "Determiner", "Noun", "Noun"], "Reschedule the afternoon session."),
            (["Adverb", "Verb", "Noun", "Preposition"], "Quickly send mail by courier."),
        ]:
            with self.subTest(tags=tags, text=text[:50]):
                self.assertEqual(syntax(example(lambda _, t=tags: t), text), 176)

    def test_incomplete_subject_with_predicate(self):
        self.assertEqual(
            syntax(example(lambda _: ["Pronoun", "Verb", "Noun", "Preposition"]), "I found keys in the"),
            560,
        )

    def test_non_tail_and_superseded_decode(self):
        g = example()
        old = g.offer(1, 11 * 512, True)
        g.offer(1, 12 * 512, False)
        g.finish(old, CLAUSE)
        self.assertEqual(g.wait(16 * 512, 192, False), 176)
        self.assertEqual(g.rows[-1]["reason"], "no_tail")

    def test_missing_and_tentative(self):
        g = example()
        for i in range(3):
            self.assertEqual(g.wait((12 + i) * 512, 32 * i, False), 176)
        self.assertEqual(g.wait(15 * 512, 176, True), 176)
        self.assertEqual(g.rows, [])
        self.assertEqual(g.wait(16 * 512, 200, False), 176)
        self.assertEqual(g.rows[0]["reason"], "no_tail")

    def test_first_decision_is_final_even_when_decode_arrives_late(self):
        g = example()
        item = g.offer(1, 11 * 512, True)
        self.assertEqual(g.wait(16 * 512, 192, False), 176)
        g.finish(item, CLAUSE)
        self.assertEqual(g.rows[0]["reason"], "pending")
        self.assertIsNone(g.rows[0]["job"]["ready_ns"])
        g.start(2)
        g.finish(item, CLAUSE)
        self.assertIsNone(g.latest)

    def test_new_speech_blocks_reuse_within_same_segment(self):
        g = example()
        self.assertEqual(syntax(g), 560)
        self.assertEqual(g.wait(17 * 512, 0, False), 176)
        self.assertEqual(g.rows[0]["outcome"], "resumed")
        g.finish(g.offer(1, 21 * 512, True), CLAUSE)
        self.assertEqual(g.wait(26 * 512, 192, False), 176)
        self.assertEqual(g.rows[1]["reason"], "already_extended")

    def test_stale_coverage_and_stalled_reader(self):
        g = example()
        self.assertEqual(syntax(g, sample=9 * 512), 176)
        self.assertEqual(g.rows[-1]["reason"], "stale")
        g = example()
        g.clock = lambda: READS[10] + 450_000_001
        self.assertEqual(syntax(g), 176)
        self.assertEqual(g.rows[-1]["reason"], "stale")

    def test_tag_never_holds_reader_lock_or_leaks_across_segments(self):
        entered, release, returned = threading.Event(), threading.Event(), threading.Event()

        def tag(text):
            entered.set()
            release.wait(3)
            return TAGS

        g = example(tag)
        ticket = g.offer(1, 11 * 512, True)
        decoded = threading.Thread(target=g.finish, args=(ticket, CLAUSE))

        def mic():
            g.wait(16 * 512, 192, False)
            g.start(2)
            returned.set()

        decoded.start()
        self.assertTrue(entered.wait(1))
        reader = threading.Thread(target=mic)
        reader.start()
        try:
            self.assertTrue(returned.wait(1))
        finally:
            release.set()
            reader.join()
            decoded.join()
        self.assertEqual(g.rows[0]["reason"], "pending")
        self.assertIsNone(g.latest)


def synthetic(text, *, resume=False):
    """Drive the instrumented production reader with one voiced run.

    The synthetic source has a barrier after the first silent frame so the test
    can deterministically exercise both branches without a timing sleep.
    """
    extra = [0] * 10 + [8000] * 10 if resume else []
    pcm = np.repeat(np.array([8000] * 10 + extra + [0] * 22, dtype="<i2"), 512).tobytes()
    finished = threading.Event()

    class Raw(io.BytesIO):
        def read(self, n):
            if self.tell() == 11 * 1024 and not finished.wait(2):
                raise AssertionError("Missing tail decode")
            return super().read(n)

    class VAD:
        def voice_confidence(self, block):
            return 1.0 if block[1] else 0.0

    class Probe(gate.Gate):
        def finish(self, job, decoded):
            super().finish(job, decoded)
            if job.tail:
                finished.set()

    meter = gate.baseline.Meter(Raw(pcm))
    g = Probe(lambda _: TAGS, meter.read_ns)
    ns = dict(vars(recognize), transcribe=lambda model, audio: text)
    process = gate.instrument(gate.RECOGNIZE.read_bytes(), ns, g, meter)
    out = io.StringIO()
    process(meter, None, VAD(), out, timed=True, retry_empty=True)
    events = [dict(kind=k, text=t, sample=n) for k, t, n in map(json.loads, out.getvalue().splitlines())]
    return dict(
        events=events, origin_ns=0, segments=meter.segments, decisions=g.rows, read_ns=meter.read_ns
    )


class TestOverlay(unittest.TestCase):
    def test_real_queue_hooks_on_constructed_audio(self):
        native = recognize.recognize
        for text, end in ((CLAUSE, 576), ("When does the ferry leave?", 192), ("", 192)):
            with self.subTest(text=text):
                record = synthetic(text)
                gate.validate_decisions(record)
                self.assertEqual(record["segments"][-1][2], end)
                self.assertIs(recognize.recognize, native)

    def test_real_queue_resume_has_one_extension(self):
        r = synthetic(CLAUSE, resume=True)
        gate.validate_decisions(r)
        self.assertEqual([v["outcome"] for v in r["decisions"]], ["resumed", "reset"])
        self.assertEqual(r["segments"][-1][2], 192)

    def test_interrogative_fragment_does_not_receive_extension(self):
        self.assertFalse(gate.eligible("Which flight leaves from the"))

    def test_decisions_report_audit_only_sender_lag(self):
        r = synthetic(CLAUSE)
        r.update(
            origin_ns=r["read_ns"][0],
            sent_ns=[0] * 50,
            block=1,
            source=1,
            direction=1,
            spans=[dict(case=1, gap=0, start=0, stop=32 * 512)],
        )
        (row,) = list(gate.decision_rows([r]))
        self.assertGreater(row["sender_age_ms"], 450)
        self.assertEqual(row["reason"], "extend")
        self.assertNotIn("text", row)

    def test_tampered_reading_rejected(self):
        source = synthetic(CLAUSE)
        for key, value in (
            ("sample", 40 * 512),
            ("segment", 0),
            ("ready_ns", 10**30),
            ("tail", False),
            ("tags", []),
            ("text", "The book opens in spring."),
        ):
            with self.subTest(key=key):
                r = deepcopy(source)
                r["decisions"][0]["job"][key] = value
                with self.assertRaises(ValueError):
                    gate.validate_decisions(r)

    def test_tampered_decision_rejected(self):
        source = synthetic(CLAUSE)
        for key, value in (
            ("sample", 12 * 512),
            ("reason", "pending"),
            ("stop", 24 * 512),
            ("outcome", "reset"),
            ("used", True),
            ("quiet_ms", 160),
        ):
            with self.subTest(key=key):
                r = deepcopy(source)
                r["decisions"][0][key] = value
                with self.assertRaises(ValueError):
                    gate.validate_decisions(r)

    def test_private_schedule_does_not_mutate_prior_comparison(self):
        with patch.object(gate, "verify_pins"):
            module = gate.driver()
        self.assertEqual(gate.baseline.ARMS, (176, 560))
        self.assertEqual(module.ARMS, (176, "selective"))
        self.assertEqual(
            [b["arm"] for b in module.schedule()],
            [176, "selective", "selective", 176, "selective", 176, 176, "selective"],
        )
        self.assertEqual(module.command("selective")[3], "bench.preview_selective")
        self.assertEqual(gate.baseline.command(176)[3], "bench.preview_boundary")
        rows = [
            dict(
                source=b["source"],
                direction=b["direction"],
                arm=b["arm"],
                case=i,
                left=module.CASES[i][0],
                right=module.CASES[i][1],
                gap=module.CASES[i][2],
                start=0,
                stop=1000,
                b_mark=400,
                b_on=50,
                first_ms=None,
                reset=True,
                shared_segment=False,
                both_clean=True,
                left_exact=True,
                mixed=False,
                mixed_final=False,
                full_join=False,
                matched=False,
                early=False,
                by120=False,
                received_by120=False,
                final_exact=False,
                lost=False,
                identity_match=False,
            )
            for b in module.schedule()
            for i in b["order"]
        ]
        pairs = module.paired(rows)
        self.assertEqual(len(pairs), 60)
        self.assertEqual(len(module.summarize(pairs)), 45)
        self.assertIn("n_selective", module.summarize(pairs)[0])
        self.assertNotIn("n560", module.summarize(pairs)[0])

    def test_pin_is_mandatory(self):
        with self.assertRaises(ValueError):
            gate.instrument(gate.RECOGNIZE.read_bytes() + b" ", {}, None, None)


if __name__ == "__main__":
    unittest.main()
