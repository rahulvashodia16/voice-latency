import sqlite3
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from bench.spend import aggregate, category, write


class Spending(unittest.TestCase):
    def test_realtime_text_charges_remain_distinct_from_audio(self):
        for model in ("gpt-realtime-2.1-mini", "gpt-realtime-2.1"):
            self.assertEqual(category("openai", model + " text"), "text generation")
            self.assertEqual(category("openai", model + " speech"), "voice synthesis")

    def test_paired_recognizers(self):
        for arm in ("flux", "nova"):
            self.assertEqual(category("deepgram", arm + " interim screen"), "recognition screens")

    def test_exclusive_window_readonly_and_no_details(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "fees?.sqlite"
            start = datetime.fromtimestamp(60, timezone.utc)
            end = datetime.fromtimestamp(3600, timezone.utc)
            with self.assertRaises(FileNotFoundError):
                aggregate(path, start, end)
            db = sqlite3.connect(path)
            with db:
                db.execute("CREATE TABLE fees(provider,detail,micros,stamp)")
                db.executemany(
                    "INSERT INTO fees VALUES(?,?,?,?)",
                    [
                        ("deepgram", "nova-3-audit", 20000, 60),
                        ("openai", "never export default", 39, 62),
                        ("openai", "text fast", 42, 100),
                        ("elevenlabs", "eleven_something", 23400, 140),
                        ("deepgram", "out of range", 900, 59),
                        ("openai", "out of range", 400, 3600),
                    ],
                )
            db.close()
            old = path.read_bytes()
            rows = aggregate(path, start, end)
            out = path.parent / "spend.csv"
            write(out, rows)
            self.assertEqual(old, path.read_bytes())
            self.assertEqual([r["fee_rows"] for r in rows], [1, 1, 2])
            self.assertEqual(rows[-1]["estimated_usd"], "0.000081")
            self.assertEqual(rows[0]["activity"], "return audio audit")
            self.assertNotIn("never export", out.read_text())
            self.assertNotIn("out of range", out.read_text())
            with self.assertRaises(ValueError):
                aggregate(path, start.replace(tzinfo=None), end)
