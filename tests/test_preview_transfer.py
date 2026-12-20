"""Constructed samples, receipts and clocks only. No system speech, Swift, model or player."""

import io
import json
import unittest
from copy import deepcopy
from unittest.mock import patch

from bench import preview_transfer as trial

A = "The harbor is closed today."
B = "Will the ferry arrive tomorrow?"
C = "Which birds migrate farther?"
F = trial.FRAME


def scheduler():
    with patch.object(trial.gate, "verify_pins"):
        return trial.driver()


def fake_stream(replay, order):
    # Deliberately DIFFERENT inaudible pre-roll before the two suffixes.
    raw = [bytes(2 * F) + b"\x00\x20" * (4 * F) + bytes(2 * F)]
    raw.extend(bytes((v, 0)) * F + b"\x00\x20" * (4 * F) for v in (3, 7))
    labels = [dict(text=t, end_ms=160) for t in (A, B, C)] * 12
    pcm, spans = trial.payload(replay, raw * 12, labels, order)
    return pcm, spans, labels


def silent(replay):
    records = []
    for spec in replay.schedule():
        pcm, spans, labels = fake_stream(replay, spec["order"])
        block = dict(spec, spans=spans, pcm_sha256=trial.digest(pcm))
        sent = [i * 20_000_000 for i in range(1, len(pcm) // (2 * trial.PACKET) + 1)]
        r = dict(
            **block,
            ready=dict(recognize=trial.gate.PIN, python="test", vad="x", vad_weights="y", versions={}),
            sent_ns=sent,
            startup_ns=1,
            origin_ns=0,
            read_ns=[trial.base.stamp(sent, i) for i in range(F, len(pcm) // 2 + 1, F)],
            cpu_ns=0,
            total_cpu_ns=0,
            loads=[[320, 1]],
            events=[],
            segments=[],
            stream_sha256=block["pcm_sha256"],
        )
        if spec["arm"] == "selective":
            r["decisions"] = []
        records.append(r)
    plan = dict(blocks=[{k: r[k] for k in block} for r in records])
    return records, plan, {1: labels, 2: labels}


class TestTransfer(unittest.TestCase):
    def setUp(self):
        self.replay = scheduler()

    def test_balance_common_pcm_and_unmarked_command(self):
        blocks = self.replay.schedule()
        self.assertEqual(
            [r["arm"] for r in blocks],
            [176, "selective", "selective", 176] + ["selective", 176, 176, "selective"],
        )
        self.assertEqual(blocks[0]["order"], blocks[2]["order"][::-1])
        self.assertEqual(len(trial.base.CASES), 15)
        self.assertEqual(
            self.replay.command("selective")[3:], ["bench.preview_selective", "--worker", "selective"]
        )
        pcm, spans, _ = fake_stream(self.replay, blocks[0]["order"])
        for a, b in zip(spans[:12], spans[12:], strict=True):
            self.assertEqual(a["item"], b["item"])
            self.assertNotEqual(a["kind"], b["kind"])
            self.assertEqual(a["common_sha256"], b["common_sha256"])
            self.assertNotEqual(a["gap_sha256"], b["gap_sha256"])
            self.assertEqual(a["b_on"] - a["a_end"], 5120)
            self.assertEqual(a["common_end"] - a["a_end"], 4608)
            self.assertNotEqual(
                pcm[2 * a["common_end"] : 2 * a["b_on"]], pcm[2 * b["common_end"] : 2 * b["b_on"]]
            )
            self.assertEqual(a["stop"] % F, 0)
            self.assertEqual(a["stop"] % trial.PACKET, 0)

    def test_all_misses_preserved_and_reordered_blocks_rejected(self):
        records, plan, labels = silent(self.replay)
        output = trial.tables(self.replay, records, plan, labels)
        self.assertEqual(
            [len(output[k]) for k in ("blocks", "cases", "paired", "contrasts")], [8, 192, 96, 48]
        )
        for row in output["summary"]:
            self.assertEqual(row["pairs"], 4 * row["scripts"])
            self.assertEqual(row["pairs"], row["neither"])
        self.assertNotIn("final", output["cases"][0])
        self.assertIn(b"extension_ms", trial.csv_bytes(output["decisions"]))
        with self.assertRaises(ValueError):
            trial.tables(self.replay, records[::-1], plan, labels)
        with self.assertRaises(ValueError):
            trial.paired(self.replay, output["cases"][:-1])
        records[0]["stream_sha256"] = "wrong"
        with self.assertRaises(ValueError):
            trial.tables(self.replay, records, plan, labels)

    def reading(self, case, updates, offset=-1):
        _, spans, labels = fake_stream(self.replay, list(range(24)))
        s = spans[case]
        on, end = s["b_on"], s["b_mark"]
        events = [
            dict(kind="partial", text=t, sample=on + F, dropped=d, arrival_ns=end * 62500 + offset)
            for t, d in updates
        ]
        record = dict(
            source=1,
            direction=1,
            block=1,
            arm=176,
            events=events,
            segments=[["start", s["a_end"] - F, None], ["end", end + F, 192]],
            sent_ns=[0] * (s["stop"] // trial.PACKET),
            read_ns=[0] * (s["stop"] // F),
        )
        return trial.score(record, s, labels, [])

    def test_single_fresh_update_and_unrounded_cutoffs(self):
        row = self.reading(0, [(A, False), (B, False), (A + " " + B, True)])
        self.assertTrue(row["suffix_matched"])
        self.assertFalse(row["matched"])
        for offset, early, by120 in [
            (-1, True, True),
            (0, False, True),
            (120000000, False, True),
            (120000001, False, False),
        ]:
            row = self.reading(0, [(A + " " + B, False)], offset)
            self.assertEqual((row["early"], row["by120"]), (early, by120))
            self.assertTrue(row["final_exact"])

    def test_intrusion_mixture_and_correction_stay_distinct(self):
        row = self.reading(12, [("harbor " + C, False)])
        self.assertTrue(row["intrusion"])
        self.assertFalse(row["mixed"] or row["matched"])
        corrected = self.reading(12, [(A + " " + C, False), (C, False)])
        self.assertTrue(corrected["mixed"] and corrected["final_exact"])
        self.assertFalse(corrected["intrusion_final"] or corrected["mixed_final"])
        self.assertFalse(self.reading(12, [(A + " " + C, False)])["matched"])

    def test_pre_roll_and_delayed_decisions_cannot_prove_prefix_only(self):
        _, spans, _ = fake_stream(self.replay, list(range(24)))
        s = spans[0]
        sent = [i * 20_000_000 for i in range(1, 101)]
        cut = s["common_end"]
        deadline = trial.base.stamp(sent, cut + 1)
        for sample, t, eligible in (
            (cut, deadline - 1, True),
            (cut, deadline, False),
            (cut + 1, deadline - 1, False),
        ):
            d = dict(
                sample=sample,
                segment=1,
                job=None,
                decided_ns=t,
                quiet_ms=176,
                reason="no_tail",
                outcome="reset",
                stop=sample,
                stop_quiet=176,
            )
            r = dict(block=1, source=1, direction=1, origin_ns=0, spans=[s], decisions=[d], sent_ns=sent)
            (choice,) = trial.decisions(r)
            self.assertEqual(choice["prefix_only"], eligible)
            self.assertNotIn("text", choice)

    def test_verify_only_recomputes_outputs_and_rejects_tampering(self):
        records, plan, labels = silent(self.replay)
        plan.update(methods_sha256=trial.digest(b"methods"))
        digest = trial.digest(trial.encoded(plan))
        raw = b"".join(json.dumps(r).encode() + b"\n" for r in records)
        files = {
            "methods.zip": b"methods",
            "plan.json": trial.encoded(plan),
            "plan.sha256": f"{digest}  plan.json\n".encode(),
            "observed.jsonl": raw,
            "observed.sha256": (trial.digest(raw) + "\n").encode(),
            "runtime.json": trial.encoded(records[0]["ready"]),
        }
        for k, v in trial.tables(self.replay, records, plan, labels).items():
            files[k + ".csv"] = trial.csv_bytes(v)
        argv = ["test", "--verify", ".local/work/synthetic-only", "--plan-sha256", digest]
        with (
            patch.object(trial.sys, "argv", argv),
            patch.object(trial.sys, "stdout", io.StringIO()),
            patch.object(trial, "driver", return_value=self.replay),
            patch.object(trial, "assemble", return_value=(plan, {}, labels)),
            patch.object(trial, "archive", return_value=b"methods"),
            patch.object(trial.Path, "read_bytes", lambda path: files[path.name]),
            patch.object(trial.Path, "open", side_effect=AssertionError("File write")),
            patch.object(trial.renderer, "render", side_effect=AssertionError("Rendering")),
            patch.object(trial, "collect", side_effect=AssertionError("Playback")),
        ):
            trial.main()
            for name in ("plan.json", "methods.zip", "observed.jsonl", "summary.csv"):
                original = files[name]
                files[name] += b"x"
                with self.assertRaises(ValueError):
                    trial.main()
                files[name] = original

    def test_opposing_changes_use_same_item_voice_and_order(self):
        records, plan, labels = silent(self.replay)
        pairs = deepcopy(trial.tables(self.replay, records, plan, labels)["paired"])
        pairs[0]["by120_selective"] = True
        pairs[12]["mixed_selective"] = True
        rows = list(trial.contrasts(pairs))
        self.assertEqual(rows[0]["dependent_by120_delta"], 1)
        self.assertEqual(rows[0]["separate_mixed_delta"], 1)
        self.assertFalse(any(r["separate_mixed_delta"] for r in rows[1:]))


if __name__ == "__main__":
    unittest.main()
