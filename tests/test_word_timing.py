import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from bench.word_timing import evaluate, measure, summarize


def endpoint(end=2.31, window=2.54):
    return dict(
        event="EndOfTurn",
        text="test",
        window=window,
        time_ms=2240,
        words=[dict(start=1.8, end=end, word="test")],
    )


def row(*events):
    return dict(
        system="regional",
        offset_ms=40,
        events=list(events),
        ends=len(events),
        edits=0,
        max_schedule_slip_ms=0.51,
        index=1,
        source="a.flac",
    )


class TestWordTiming(unittest.TestCase):
    def test_word_window_and_arrival_are_distinct_clocks(self):
        r = measure(row(endpoint()), 2000)
        self.assertEqual((r["word_ms"], r["window_ms"], r["arrival_ms"]), (-130, 100, 240))
        self.assertEqual(r["lag_ms"], 230)

    def test_last_nonempty_final_without_cherry_picking(self):
        first = endpoint(1.99)
        last = endpoint(2.41)
        r = row(first, last)
        r["events"].append(dict(event="EndOfTurn", text="", window=3.2))
        result = measure(r, 2000)
        self.assertEqual((result["word_ms"], result["ends"]), (-30, 2))
        last["words"] = []
        self.assertIsNone(measure(r, 2000)["word_ms"])

    def test_missing_preserved_at_aggregation(self):
        items = [dict(sample="tiny", **measure(r, 2000)) for r in (row(endpoint()), row())]
        (s,) = summarize(items)
        self.assertEqual((s["offers"], s["timed"], s["word_before"], s["window_before"]), (2, 1, 1, 0))

    def test_invalid_nonfinite_word_is_not_scored(self):
        with self.assertRaises(ValueError):
            measure(row(endpoint(end=float("nan"))), 2000)

    def test_uses_exact_bytes_once_per_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            manifest = folder / "input.json"
            manifest.write_text(json.dumps({"turns": [{"file": "a.flac", "end_ms": 2000}]}))
            audio = folder / "a.flac"
            audio.write_bytes(b"hello")
            r = dict(row(endpoint()), sha256=hashlib.sha256(b"hello").hexdigest())
            source = folder / "events"
            source.write_text(json.dumps(r) + "\n")
            args = "tiny", manifest, [source], ("regional",)
            self.assertEqual(len(evaluate(*args)), 1)
            with self.assertRaises(ValueError):
                evaluate("tiny", manifest, [source, source], ("regional",))
            audio.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                evaluate(*args)
