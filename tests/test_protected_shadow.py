"""Synthetic tests only. No datasets, services or recognizers."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from bench.protected_report import assess, paired, summarize
from bench.protected_shadow import detect


def primary(text, scores=()):
    words = [dict(word=w, confidence=s) for w, s in zip(text.split(), scores, strict=False)]
    event = dict(kind="EndOfTurn", text=text, words=words)
    return dict(region="in", events=[event])


def local(text, reference):
    return dict(codec="PCMU", model="other", turn=1, text=text, reference=reference)


class Detector(unittest.TestCase):
    def test_single_disagreement(self):
        for a, b, expected in [
            ("9", "Q", "quantity_letter"),
            ("twenty seven", "H", "quantity_letter"),
            ("20", "thirty-seven", "quantity"),
            ("-3", "3", "operator"),
            ("12.05", "12.5", "quantity"),
            ("fifty", "ferry", "quantity"),
            ("do not", "do", "negation"),
            ("can't", "can", "negation"),
            ("yes", "false", "polarity"),
            ("remove", "keep", "action"),
            ("hours", "minutes", "unit"),
            ("plus", "minus", "operator"),
            ("R", "S", "letter"),
        ]:
            with self.subTest(a=a, b=b):
                x = f"They said {a} in the message"
                y = f"They said {b} in the message"
                self.assertEqual(detect(x, y).kind, expected)
                self.assertEqual(detect(y, x).kind, expected)

    def test_equivalent_renderings(self):
        for a, b in [
            ("cannot", "can’t"),
            ("don't", "do not"),
            ("won’t", "will not"),
            ("24", "twenty-four"),
            ("07", "zero seven"),
            ("4.30", "four point three zero"),
            ("5%", "five percent"),
            ("+8", "plus eight"),
        ]:
            with self.subTest(a=a, b=b):
                self.assertIsNone(detect(f"She said {a} on Friday.", f"she SAID {b} on Friday?"))

    def test_requires_anchors(self):
        for a, b in [
            ("", "Can he pay the fee today"),
            ("use 6 here", "use 7 here"),
            ("812 is red", "812 is green"),
            ("812 was 3", "812 was 4"),
            ("we liked the green pencil", "we liked the blue pencil"),
            ("we liked a red pencil", "we liked the red pencil"),
            ("now sell three red bikes", "now buy two red bikes"),
            ("please buy the big red bike", "please sell the big green bike"),
            ("x " * 121 + "one", "x " * 121 + "two"),
        ]:
            with self.subTest(a=a, b=b):
                self.assertIsNone(detect(a, b, complete=True))

    def test_edge_needs_complete(self):
        a, b = "the total cost is twelve", "the total cost is twenty"
        self.assertIsNone(detect(a, b))
        self.assertEqual(detect(a, b, complete=True).kind, "quantity")
        self.assertIsNone(detect("yes go home now", "no go home now", complete=True))
        a, b = "never unlock the entrance door", "unlock the entrance door"
        self.assertIsNone(detect(a, b))
        self.assertEqual(detect(a, b, complete=True).kind, "negation")

    def test_word_boundaries_survive_expansion(self):
        a, b = "we would like 61", "we would like 71"
        self.assertIsNone(detect(a, b))
        self.assertIsNone(detect(a, b, complete=True))
        self.assertIsNone(detect("please " + a, "please " + b))
        self.assertEqual(detect("please " + a, "please " + b, complete=True).kind, "quantity")
        self.assertIsNone(detect("can't we go back now", "can we go back now"))

    def test_confidence_tracks_original_slot(self):
        a, b = "please put 67 in the box", "please put 68 in the box"
        scores = [0.15, 0.98, 0.91, 0.07, 0.99, 0.99]
        self.assertFalse(detect(a, b, scores).low)
        for score in [0, 0.32, 0.89]:
            scores[2] = score
            self.assertTrue(detect(a, b, scores).low)
        for score in [None, float("nan"), float("inf"), -1, 2, "0.20", True]:
            scores[2] = score
            self.assertIsNone(detect(a, b, scores).confidence)
        self.assertIsNone(detect(a, b, [0.01]).confidence)
        omission = detect("we do like this sample", "we do not like this sample", [0.01] * 5)
        self.assertIsNone(omission.confidence)
        self.assertFalse(omission.low)


class Report(unittest.TestCase):
    def test_reference_does_not_change_decision(self):
        a, b = "the count was nine per box", "the count was five per box"
        line = primary(a, [0.99, 0.99, 0.99, 0.42, 0.99, 0.99])
        rows = [assess(line, local(b, ref)) for ref in (a, b, "the count was six per box")]
        self.assertEqual({(r["kind"], r["confidence"]) for r in rows}, {("quantity", 0.42)})
        for group in summarize(rows):
            self.assertEqual(group["n"], 3)
            self.assertEqual(group["flags"], 3)
            self.assertEqual(group["exact_false_alarms"], 1)
            self.assertEqual(group["probe_false_alarms"], 1)
            self.assertEqual(group["confirmed_captures"], 1)
            self.assertEqual(group["numeric_captures"], 1)
            self.assertEqual(group["unverified"], 1)

    def test_bad_allocations_fail_closed(self):
        a, b = "please hold the gate open", "please close the gate open"
        line = primary(a, [0.02] * 5)
        line["events"][0]["words"][1]["word"] = "else"
        row = assess(line, local(b, b))
        self.assertEqual(row["kind"], "action")
        self.assertIsNone(row["confidence"])
        self.assertFalse(row["low"])
        self.assertIsNone(assess(line, local("", b))["kind"])
        self.assertIsNone(assess(dict(line, failure="timeout"), local(b, b))["kind"])
        line["events"] *= 2
        self.assertFalse(assess(line, local(b, b))["valid_primary"])

    def test_strict_match_preserves_sign(self):
        a, b = "we need six here today", "we need 7 here today"
        row = assess(primary(a), local(b, "we need -7 here today"))
        self.assertTrue(row["critical_error"])
        self.assertFalse(row["opportunity"])

    def test_full_join(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            lines, window = root / "lines", root / "window"
            lines.mkdir()
            window.mkdir()
            schedule = [
                dict(uid="source", kind=k, region=r, pcm=k)
                for k, r in [("phone", "in"), ("phone", "global"), ("dither", "in"), ("wide", "in")]
            ]
            (lines / "plan.json").write_text(json.dumps(dict(order=schedule, manifest="digest")))
            records = [
                dict(job, state=state, events=primary("the count was nine per box")["events"])
                for state in ("started", "terminal")
                for job in schedule
            ]
            log = lines / "records.jsonl"
            log.write_text("".join(json.dumps(r) + "\n" for r in records))
            samples = [
                dict(source="input", turn=1, sha256=k, codec=c, reference="the count was five per box")
                for k, c in [("wide", "linear"), ("phone", "PCMU")]
            ]
            models = ["m1", "m2"]
            plan = dict(inputs={"input": "digest"}, models=models, samples=samples)
            (window / "plan.json").write_text(json.dumps(plan))
            results = [dict(s, text=s["reference"], model=m) for m in models for s in samples]
            output = window / "results.jsonl"
            output.write_text("".join(json.dumps(r) + "\n" for r in results))
            rows = [assess(line, r) for line, r in paired(lines, window)]
            self.assertEqual(len(rows), 6)
            groups = list(summarize(rows))
            self.assertEqual(len(groups), 12)
            self.assertEqual(sum(r["confirmed_captures"] for r in groups), 6)
            self.assertEqual(sum(r["missing_confidence"] for r in groups), 6)
            with self.assertRaisesRegex(ValueError, "Incomplete transformation"):
                list(paired(lines, window, 8))
            converted = [dict(s, dither=8, sha256=s["sha256"] + "-modified") for s in samples]
            (window / "plan.json").write_text(json.dumps(dict(plan, samples=samples + converted)))
            complete = [
                dict(s, text=s["reference"], model=m) for m in models for s in samples + converted
            ]
            output.write_text("".join(json.dumps(r) + "\n" for r in complete))
            self.assertEqual(len(list(paired(lines, window, 8))), 6)
            self.assertTrue(all(r["dither"] == 8 for _, r in paired(lines, window, 8)))
            (window / "plan.json").write_text(json.dumps(plan))
            output.write_text("".join(json.dumps(r) + "\n" for r in results))
            with log.open("a") as f:
                f.write(json.dumps(records[-1]) + "\n")
            with self.assertRaises(ValueError):
                list(paired(lines, window))
            log.write_text("".join(json.dumps(r) + "\n" for r in records))
            results[-1]["sha256"] = "changed"
            output.write_text("".join(json.dumps(r) + "\n" for r in results))
            with self.assertRaises(ValueError):
                list(paired(lines, window))
            output.write_text("".join(json.dumps(r) + "\n" for r in results[:-1]))
            with self.assertRaises(ValueError):
                list(paired(lines, window))


if __name__ == "__main__":
    unittest.main()
