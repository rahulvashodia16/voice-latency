"""Worker-local stalls. A synthetic loop never runs providers or an SDK."""

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from control.admission import RecordedMeter
from workers import common


class Clock:
    now = 0
    cpu = 0

    def call_later(self, seconds, callback):
        return SimpleNamespace(cancel=Mock())

    def monotonic_ns(self):
        return self.now

    def thread_time_ns(self):
        return self.cpu

    def use(self, wall_ms, cpu_ms=0):
        self.now += wall_ms * 1_000_000
        self.cpu += cpu_ms * 1_000_000


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.messages = []

        def send(event, **fields):
            self.messages.append(dict(event=event, **fields))

        for target, value in (
            ("asyncio", SimpleNamespace(get_running_loop=lambda: self.clock)),
            ("time", self.clock),
            ("send", send),
        ):
            patcher = patch.object(common, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def summary(self):
        return self.messages[-1]["media"]["synchronous"]

    def test_due_intersection_cpu_and_error(self):
        trace = common.Trace(live=True, measure_media=True)
        trace.log("ready")
        self.clock.use(16)
        with trace.media.synchronous("reserve"):
            self.clock.use(9, 3)
        self.clock.use(20)
        with self.assertRaises(ValueError):
            with trace.media.synchronous("reserve"):
                self.clock.use(7, 2)
                raise ValueError("private detail")
        trace.end()
        self.assertNotIn("private", json.dumps(self.messages))
        self.assertEqual(
            self.summary()["reserve"],
            dict(
                count=2,
                total_ns=16_000_000,
                overdue_ns=12_000_000,
                peak_ns=9_000_000,
                peak_at_ns=25_000_000,
                peak_cpu_ns=3_000_000,
            ),
        )
        self.assertEqual(self.messages[-1]["media"]["loop_lag"]["peak_ms"], 32)

    def test_nonexperimental_and_trace_failure(self):
        unmeasured = common.Trace(live=True)
        unmeasured.log("ready")
        unmeasured.end()
        self.assertNotIn("media", self.messages[-1])
        trace = common.Trace(live=True, measure_media=True)
        trace.log("ready")

        def blocked(event, **fields):
            self.clock.use(21, 1)
            raise BrokenPipeError

        with (
            patch.object(common, "send", blocked),
            patch.object(self.clock, "thread_time_ns", side_effect=OSError),
        ):
            with self.assertRaises(BrokenPipeError):
                trace.log("silent")
        trace.end()
        record = self.summary()["trace_write"]
        self.assertEqual(record["count"], 2)
        self.assertEqual(record["peak_ns"], 21_000_000)
        self.assertIsNone(record["peak_cpu_ns"])
        self.assertEqual(record["overdue_ns"], 1_000_000)

    def test_ledger_clocks_cover_success_error_and_only_after_ready(self):
        trace = common.Trace(live=True, measure_media=True)
        with (
            tempfile.TemporaryDirectory() as path,
            closing(RecordedMeter(Path(path, "isolated.sqlite"), trace)) as meter,
        ):
            meter.reserve("openai", 12, "startup")
            trace.log("ready")
            slot = meter.admission.request("openai")
            slot.pool.renew(slot)
            slot.finish(certain=False)
            row = meter.reserve("openai", 12, "private")
            with self.assertRaises(ValueError):
                meter.reserve("openai", 0, "fault")
            meter.settle_openai(row, 12, 1)
            meter.settle_openai(row, 12, 2)
            self.assertEqual(meter.total(), {"openai": 13})
            trace.end()
            meter.reserve("openai", 1, "shutdown")
            self.assertEqual(
                {name: block["count"] for name, block in self.summary().items()},
                dict(
                    trace_write=3, permit_begin=1, permit_renew=1, permit_finish=1, reserve=2, settle=1
                ),
            )
            self.assertEqual(
                [m["event"] for m in self.messages],
                ["ready", "permit_begin", "permit_end", "stt_packets", "input_stats"],
            )
            self.assertNotIn("private", json.dumps(self.messages))
