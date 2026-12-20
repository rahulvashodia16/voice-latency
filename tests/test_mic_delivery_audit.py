"""Synthetic, offline checks for the auxiliary source-versus-recorder diagnostic."""

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from bench.mic_delivery_audit import compare, digest, trial


def signal(n):
    rng = np.random.default_rng(719238)
    return (rng.choice([-1, 1], n) * rng.integers(1280, 6433, n)).astype(np.int16)


class TestMicIntegrity(unittest.TestCase):
    def test_source_edges_and_two_independent_zero_ranges(self):
        x = signal(480 * 20 + 96)
        z = np.zeros(480, dtype=np.int16)
        y = np.r_[z, x[480:2400], z, x[2400:5000], z[:128], x[5000:-96], z]
        before = (x.copy(), y.copy())
        report = compare(x, y, original_start=608)
        self.assertEqual(report["diagnostic"], "inspect")
        self.assertEqual([r["span"] for r in report["unmatched_source"]], [[0, 480], [9600, 9696]])
        self.assertEqual([r["span"] for r in report["between_mic_runs"]], [[2400, 2880], [5480, 5608]])
        self.assertEqual(report["unmatched_above_one_count"], 576)
        self.assertEqual(report["extra_frames_between_matches"], 608)
        self.assertEqual(report["at_saved_start"]["offset"], 608)
        self.assertGreater(report["at_saved_start"]["different"], 2400)
        self.assertTrue(all(np.array_equal(m, n) for m, n in zip(before, (x, y), strict=True)))

    def test_one_count_tolerance_and_ambiguous_repeats(self):
        x = signal(8192)
        y = np.r_[np.zeros(10), x + 1, np.zeros(12)]
        result = compare(x, y)
        self.assertEqual(result["diagnostic"], "continuous")
        self.assertEqual(result["at_longest_run_offset"]["max_error"], 1)
        self.assertEqual(compare(x, np.r_[x, x])["diagnostic"], "indeterminate")
        self.assertEqual(compare(x, np.zeros(10000))["diagnostic"], "indeterminate")

    def test_plan_denominator_receipt_and_first_channel(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as path:
            d = Path(path)
            (d / ".trial").mkdir()
            x = signal(3000)
            sf.write(d / "a.flac", x, 48000)
            sf.write(d / "a-01.flac", np.column_stack((x, -x)), 48000)
            manifest = d / "input.json"
            manifest.write_text(json.dumps(dict(turns=[dict(file="a.flac")])))
            receipt = d / "a-01.json"
            original = dict(
                turns=[dict(aligned=False, start=0)],
                network=dict(gaps=[[88, -128]]),
                recording_sha256=digest(d / "a-01.flac"),
            )
            receipt.write_text(json.dumps(original))
            plan = dict(
                manifest=digest(manifest),
                samples={"a.flac": digest(d / "a.flac")},
                calls={"a-01": [1], "b-01": [1]},
            )
            (d / ".trial" / "plan.json").write_text(json.dumps(plan))
            first, missing = trial(manifest, d)
            self.assertEqual(first["diagnostic"], "continuous")
            self.assertFalse(first["original"]["aligned"])
            self.assertEqual(first["original"]["gaps"], [[88, -128]])
            self.assertEqual(missing["diagnostic"], "missing_recording")
            self.assertEqual(json.loads(receipt.read_text()), original)
            (d / "a-01.flac").write_bytes(b"changed")
            self.assertEqual(next(trial(manifest, d))["diagnostic"], "changed_recording")


if __name__ == "__main__":
    unittest.main()
