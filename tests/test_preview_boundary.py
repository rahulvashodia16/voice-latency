"""Pure event fixtures only. No model, audio, child processes or network."""

import json
import unittest

from bench import preview_boundary as study

A = "Could you cancel a booking for me right now?"
B = "What time does the museum close today?"
TURNS = [{"text": "My tour is on Tuesday. What time do I go?"}] * 7 + [
    {"text": A},
    {"text": B},
    {"text": "How many minutes are in two and a half hours?"},
]
SPAN = dict(case=6, left=8, right=9, gap=96, start=0, stop=51200, a_end=16000, b_on=17536, b_mark=32000)


def event(text, frame, arrived, dropped=False):
    return dict(
        kind="partial",
        sample=frame * study.FRAME,
        arrival_ns=arrived * 1_000_000,
        text=text,
        dropped=dropped,
    )


def record(*events):
    return dict(
        source=1,
        block=1,
        direction=1,
        arm=176,
        events=list(events),
        segments=[["start", 512, None], ["end", 40960, 176]],
        sent_ns=[20_000_000 * i for i in range(1, 161)],
        read_ns=[(32 * i + 25) * 1_000_000 for i in range(1, 101)],
    )


class TestBoundary(unittest.TestCase):
    def test_frozen_targets_and_balanced_schedule(self):
        for path, expected in zip(study.INPUTS, study.MANIFESTS, strict=True):
            self.assertEqual(study.sha(path), expected)
            refs = json.loads(path.read_text())["turns"]
            for left, right in study.PAIRS:
                a, b = (study.words(refs[i - 1]["text"]) for i in (left, right))
                self.assertTrue(
                    study.mixed(
                        a + b,
                        study.exclusive_pairs(a, b),
                        study.exclusive_pairs(b, a),
                    )
                )
        blocks = study.schedule()
        self.assertEqual([b["arm"] for b in blocks], [176, 560, 560, 176, 560, 176, 176, 560])
        self.assertEqual(blocks[0]["order"], blocks[1]["order"])
        self.assertEqual(blocks[0]["order"], blocks[2]["order"][::-1])
        self.assertEqual(len(set(study.CASES)), 15)
        self.assertEqual(study.command(560)[-2:], ["--worker", "560"])

    def test_gap_keeps_mark_and_available_guards(self):
        stop, begin, zeros = study.splice(16000, 16128, 18000, 800, 320)
        self.assertEqual(stop, 16128 + study.FRAME)
        self.assertEqual(stop - 16000 + 800 - begin + zeros, 320 * 16)
        self.assertEqual(study.splice(100, 3500, 3600, 50, 96), (3600, 0, 0))

    def test_native_yields_are_passed_through(self):
        meter = study.Meter(None)

        def fake(*, question_ms):
            meter.read_ns.append(1)
            yield "start", ""
            meter.read_ns.append(2)
            quiet = question_ms + 8
            yield "end", str(quiet)

        self.assertEqual(list(meter.observe(fake, 560)), [("start", ""), ("end", "568")])
        self.assertEqual(meter.segments, [["start", 512, None], ["end", 1024, 568]])

    def test_rolling_updates_do_not_create_phantom_joins(self):
        for text in (
            "cancel cancel time museum",
            "booking cancel time museum",
            "cancel booking time time",
            B + " " + A,
            A + " " + A,
        ):
            raw = record(event(A, 27, 975), event(text, 44, 1510), event(B, 60, 2070))
            row = study.score(raw, SPAN, TURNS)
            self.assertFalse(row["mixed"])
            self.assertTrue(row["left_exact"] and row["matched"] and row["final_exact"])
            self.assertTrue(row["both_clean"] and row["shared_segment"])
        self.assertEqual((row["first_ms"], row["first_sent_ms"], row["first_received_ms"]), (70, 70, 29))
        with self.assertRaises(ValueError):
            study.exclusive_pairs(["time", "time", "museum"], ["museum"])

    def test_mix_can_be_revised_and_only_counted_once(self):
        raw = record(event(A + " " + B, 44, 1500), event(A + " " + B, 52, 1800), event(B, 62, 2050))
        row = study.score(raw, SPAN, TURNS)
        self.assertTrue(row["mixed"] and row["full_join"] and row["matched"])
        self.assertFalse(row["mixed_final"])
        raw["events"] = [event(B, 60, 2010), event("cancel that booking museum close", 65, 2150)]
        row = study.score(raw, SPAN, TURNS)
        self.assertTrue(row["mixed_final"] and row["lost"])
        self.assertFalse(row["full_join"])

    def test_stale_future_and_other_occurrences_do_not_match(self):
        raw = record(event(B, 30, 1400), event(A + " " + B, 45, 1970, True), event(B, 101, 3300))
        row = study.score(raw, SPAN, TURNS)
        self.assertFalse(row["matched"] or row["mixed"])
        self.assertTrue(row["no_text"] and row["drops"] == 1)
        raw["events"] = [event(B, 62, 2050)]
        raw["segments"].extend([["start", 45056, None], ["end", 49664, 176]])
        self.assertTrue(study.score(raw, SPAN, TURNS)["lost"])

    def test_validator_fails_on_missing_start_wrong_quiet_and_noncausal_receipt(self):
        raw = record(study.base.receipt(["start", "", 512], 960, 65_000_000))
        raw.update(stream_sha256="trace", loads=[[320, 7]])
        study.validate(raw, "trace", 51200)
        for changes in (
            {"events": []},
            {"arm": 560},
            {"stream_sha256": "bad"},
            {"read_ns": [0, *raw["read_ns"][1:]]},
        ):
            with self.assertRaises(ValueError):
                study.validate({**raw, **changes}, "trace", 51200)

    def test_repeated_recordings_are_paired_by_occurrence(self):
        rows = []
        for spec in study.schedule():
            for case in spec["order"]:
                left, right, gap = study.CASES[case]
                span = dict(SPAN, case=case, left=left, right=right, gap=gap)
                events = [event(TURNS[right - 1]["text"], 60, 2020)] if spec["arm"] == 560 else []
                rows.append(study.score({**record(*events), **spec}, span, TURNS))
        result = study.paired(rows)
        self.assertEqual(len(result), 60)
        totals = study.summarize(result)
        self.assertEqual(totals[0]["added"], 24)
        self.assertEqual(totals[0]["scripts_added"], 6)
        for bad in (rows[:-1], rows + rows[:1]):
            with self.assertRaises(ValueError):
                study.paired(bad)

    def test_offline_guard(self):
        for operation in ("connect", "bind", "sendto", "getaddrinfo"):
            with self.assertRaises(PermissionError):
                study.forbid_network("socket." + operation, ())
