"""Offline invariants. No held-out data are evaluated here."""

import unittest

import numpy as np

from workers.turn_policy import Floor

from .candidate import Probe
from .detector import Session
from .replay import replay


def sound():
    t = np.arange(4800) / 16000
    y = np.rint(6000 * np.sin(2 * np.pi * (170 * t - 90 * t**2))).astype("<i2")
    return np.pad(y, (6400, 16000))


class ProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Session()

    def launch(self, until=600):
        buf, floor = Probe(self.engine), Floor()
        for x in sound()[: 16 * until].reshape(-1, 160):
            voiced = floor.push(memoryview(x), active=False)
            buf.push(x, at_ms=floor.total, voiced=voiced, playing=floor.total <= 440)
        return buf

    def test_now_or_later_veto_is_permanent(self):
        buf = self.launch()
        self.assertTrue(buf.begin(3, 520, 440))
        buf._veto("first")
        original = buf.veto_at
        buf.push(bytes(320), at_ms=610, voiced=False, playing=False)
        buf._veto("second")
        self.assertEqual(buf.veto_at, original)
        self.assertNotEqual(buf.veto_reason, "second")
        self.assertFalse(buf.finish(3, 550, 440).joint)

    def test_chunk_contract(self):
        buf = self.launch(until=430)
        self.assertEqual(buf.predictions[-1].at, 400)
        frame = sound()[430 * 16 : 440 * 16]
        buf.push(frame, at_ms=440, voiced=True, playing=True)
        self.assertEqual(buf.predictions[-1].at, 440)
        self.assertEqual(buf.predictions[-2].at, 420)
        self.assertEqual(self.engine.net.get_providers(), ["CPUExecutionProvider"])

    def test_suffix_cannot_change_final(self):
        a, b = sound(), sound()
        b[1000 * 16 :] = 32000
        row = replay(self.engine, a, 520, 920, 80)
        changed = replay(self.engine, b, 520, 920, 80)
        self.assertEqual(row, changed)
        self.assertEqual(row["reason"], "scored")
        self.assertTrue(row["opened"])

    def test_no_output_no_resume(self):
        row = replay(self.engine, sound(), 520, 920, 80, playing=False)
        self.assertFalse(row["opened"] or row["network"] or row["joint"])

    def test_primary_only_and_stale_guard(self):
        buf = self.launch()
        for i, window, held in [
            (0, None, 440),
            (1, 199, 440),
            (2, 601, 440),
            (3, 520, None),
            (4, 520, 610),
            (5, 520, 400),
            (6, True, 440),
        ]:
            self.assertFalse(buf.begin(i, window, held))
        self.assertTrue(buf.begin(7, 520, 440))
        self.assertFalse(buf.update(7, 510, 440))
        self.assertEqual(buf.finish(7, 560, 440).reason, "no_valid_hold")

    def test_cannot_reuse_a_rejected_hold(self):
        buf = self.launch()
        self.assertFalse(buf.begin(2, 250, 440))
        self.assertFalse(buf.begin(3, 520, 440))
        self.assertFalse(buf.admissible)

    def test_duplicate_and_other_turn(self):
        buf = self.launch()
        self.assertTrue(buf.begin(4, 520, 440))
        self.assertFalse(buf.update(5, 560, 440))
        self.assertFalse(buf.begin(4, 520, 440))
        self.assertFalse(buf.begin(6, 520, 440))

    def test_no_reclaim_or_repeated_final(self):
        buf = self.launch()
        self.assertTrue(buf.begin(7, 520, 440))
        for t in range(610, 1010, 10):
            frame = sound()[(t - 10) * 16 : t * 16]
            buf.push(frame, at_ms=t, voiced=t <= 700, playing=False)
        self.assertEqual(buf.finish(7, 920, 450).reason, "no_valid_hold")
        self.assertEqual(buf.finish(7, 920, 440).reason, "no_valid_hold")

    def test_expiry(self):
        row = replay(self.engine, sound(), 520, 1570, 80)
        self.assertEqual(row["reason"], "no_valid_hold")
        self.assertFalse(row["network"])

    def test_lost_playout_or_discontinuity(self):
        buf = self.launch()
        self.assertTrue(buf.begin(2, 520, 440))
        buf.push(bytes(320), at_ms=610, voiced=False, playing=True)
        self.assertFalse(buf.update(2, 560, 440))
        buf = self.launch()
        self.assertTrue(buf.begin(2, 520, 440))
        with self.assertRaises(ValueError):
            buf.push(bytes(320), at_ms=620, voiced=False, playing=False)
        self.assertFalse(buf.update(2, 560, 440))

    def test_quiet_continuation(self):
        samples = sound()
        row = replay(self.engine, samples, 520, 820, 180)
        self.assertTrue(row["quiet_tail"])
        # 40 ms of 40 RMS units is well below Floor's 85-unit minimum.
        samples[850 * 16 : 890 * 16] = np.tile([40, -40], 320)
        row = replay(self.engine, samples, 520, 820, 180)
        self.assertFalse(row["quiet_tail"] or row["joint"])
        self.assertEqual(row["last_sound"], 700)

    def test_continuation_even_if_quiet_again(self):
        samples = sound()
        samples[850 * 16 : 890 * 16] = np.tile([400, -400], 320)
        row = replay(self.engine, samples, 520, 920, 180)
        self.assertEqual(row["reason"], "second_onset")
        self.assertFalse(row["network"] or row["joint"])

    def test_bounded_independent_streams(self):
        x, y = self.launch(until=1700), self.launch(until=1700)
        self.assertEqual(x.predictions, y.predictions)
        x.push(bytes(320), at_ms=1710, voiced=False, playing=False)
        x.push(bytes(320), at_ms=1720, voiced=False, playing=False)
        self.assertEqual(len(x.frames), 170)
        self.assertEqual(len(x.predictions), 85)
        self.assertEqual(y.current, 1700)
        for name, state in x.state.items():
            self.assertFalse(np.shares_memory(state, y.state[name]))


if __name__ == "__main__":
    unittest.main()
