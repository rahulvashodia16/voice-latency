"""Verify that dataset faults are visible before timing or inference."""

import unittest
from contextlib import redirect_stdout
from io import StringIO

import numpy as np

from .signal_health import preflight


class SignalHealthTests(unittest.TestCase):
    def check(self, signals):
        with redirect_stdout(StringIO()):
            return preflight(enumerate(signals))

    def test_silence_and_bad_conversion(self):
        with self.assertRaisesRegex(ValueError, "digitally silent"):
            self.check([np.zeros(320, "<i2")])
        with self.assertRaisesRegex(ValueError, "rounded directly"):
            self.check([np.tile(np.array([-1, 0, 1, 0], "<i2"), 80)])

    def test_live_clips_do_not_hide_systematic_faults(self):
        low = np.zeros(320, "<i2")
        good = np.tile(np.array([-32768, 32767], "<i2"), 160)
        with self.assertRaisesRegex(ValueError, "95 percent"):
            self.check([low] * 19 + [good])
        with self.assertWarnsRegex(UserWarning, "retaining every recording"):
            row = self.check([low, good])
        self.assertEqual(row["n"], 2)
        self.assertEqual(row["silent"], 1)
        self.assertEqual(row["any_frame_above_floor_min"], 1)
        self.assertEqual(row["peak_pcm16"][-1], 32768)

    def test_low_level_and_format(self):
        with self.assertRaisesRegex(ValueError, "minimum Floor"):
            self.check([np.tile(np.array([-32, 32], "<i2"), 100)])
        with self.assertRaisesRegex(ValueError, "mono PCM16"):
            self.check([np.ones(320, "f")])
        with self.assertRaisesRegex(ValueError, "no recordings"):
            self.check([])


if __name__ == "__main__":
    unittest.main()
