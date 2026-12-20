"""Synthetic checks. No design command, study data, workers, ledger or network."""

import asyncio
import copy
import hashlib
import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from bench import transfer_trial as m
from scripts.alternate_asr import VERSIONS
from scripts.models import PHONON


class Fixtures(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.tmp = Path(self.stack.enter_context(TemporaryDirectory()))
        self.arms = ["values", "phonon"]  # deliberate reverse alphabetic order
        self.spec = dict(arms=self.arms, preview_asr="v2-retry", max_drafts=None)
        self.labels, self.order = m.layout(self.arms)
        self.cfg = m.configs(self.spec, self.tmp / "mark.json")[1]
        self.plans = {}
        for a, c in self.cfg.items():
            s = vars(c).copy()
            s["input"] = s.pop("out").name
            s["answer_profile"] = "luna-default"
            pins = {"parakeet-v2": VERSIONS["v2"][1]}
            if s["strategy"] == "local-voice":
                pins["phonon"] = PHONON
            self.plans[a] = dict(
                settings=s,
                calls=self.labels,
                sources={f".local/models/{n}/{k}": v for n, d in pins.items() for k, v in d.items()},
            )
        self.history = []
        before = {k: 0 for k in m.CAPS}
        for index, row in enumerate(self.order, 1):
            after = {k: v + 1 for k, v in before.items()}
            common = dict(**row, schedule="ordered", index=index)
            self.history += [
                dict(**common, state="start", before=before, stamp_ns=4 * index),
                dict(
                    **common,
                    state="recorded",
                    after=after,
                    ledger_delta=m.ledger_delta(before, after),
                    stamp_ns=4 * index + 3,
                ),
            ]
            before = after

    def bind(self, **values):
        self.stack.enter_context(patch.multiple(m, **values))

    def write(self, path, data):
        return m.create(path, m.encode(data))

    def windows(self, history=None, complete=True):
        return m.windows(
            {"order": self.order},
            self.history if history is None else history,
            "ordered",
            complete=complete,
        )


class Plans(Fixtures):
    def test_real_parser_exact_first_balance(self):
        self.assertTrue(self.cfg["values"].direct_values)
        self.assertEqual(self.cfg["phonon"].strategy, "local-voice")
        self.assertEqual(m.validate_plans(self.arms, self.plans), self.order)
        self.assertEqual(len(self.order), 96)
        for w in m.WORKERS:
            for arm in self.arms:
                self.assertEqual(
                    sum(r["label"].startswith(w) and r["arm"] == arm for r in self.order[::2]), 12
                )
        self.assertNotEqual(self.order, m.layout(self.arms[::-1])[1])
        for invalid in (["text"], ["text", "text"], ["text", "combined", "phonon"]):
            with self.assertRaises(ValueError):
                m.layout(invalid)

    def test_model_hash_not_only_filename(self):
        for a, p in self.plans.items():
            for file in p["sources"]:
                tampered = copy.deepcopy(self.plans)
                tampered[a]["sources"][file] = "0" * 64
                with self.assertRaisesRegex(ValueError, "model"):
                    m.validate_plans(self.arms, tampered)

    def test_manual_override_and_fixed_route_forbidden(self):
        for k, v in (
            ("sip", True),
            ("pcm", False),
            ("isolated_input", False),
            ("seed", 1),
            ("only", 2),
            ("separate", False),
        ):
            tampered = copy.deepcopy(self.plans)
            tampered["values"]["settings"][k] = v
            with self.assertRaises(ValueError):
                m.validate_plans(self.arms, tampered)

    def test_json_durability(self):
        for blob in [b'{"a":1, "a":1}', b'{"a":NaN}', b'{"a":-Infinity}']:
            with self.assertRaises(ValueError):
                m.decode(blob)
        p = self.tmp / "lock"
        digest = self.write(p, {"ok": 1})
        self.assertEqual(m.read(p, digest), {"ok": 1})
        with self.assertRaises(FileExistsError):
            self.write(p, {})
        p.write_text('{"ok":1}')
        with self.assertRaisesRegex(ValueError, "external"):
            m.read(p, digest)

    def test_wrong_schema_or_schedule_rejected(self):
        p = self.tmp / "schedule"
        self.bind(SCHEDULE=p)
        body = {"links": {}, "order": self.order}
        digest = self.write(p, body)
        with patch.object(
            m, "schedule_for", return_value=({}, {}, {"links": {}, "order": self.order[::-1]})
        ):
            with self.assertRaisesRegex(ValueError, "schedule"):
                m.verify(digest)

    def test_missing_or_changed_annotation(self):
        self.bind(PANEL=self.tmp)
        p = self.tmp / "labels.csv"
        p.write_text("file,earliest_ms,central_ms,latest_ms,reason\n01.flac,100,120,140,checked tail\n")
        turn = dict(text="question", notes="new note", file="01.flac", end_ms=None)
        raw = {"turns": [turn]}
        annotated = {"turns": [dict(turn, end_ms=120)]}
        b = dict(file="01.flac", low=100, central=120, high=140, raw=120, automatic=None)
        bounds = dict(original=self.write(self.tmp / "input.json", raw), marks=m.trial.sha(p), clips=[b])
        m.check_annotations(raw, bounds, annotated, p)
        for field in ("text", "notes", "end_ms", "file"):
            with self.assertRaises(ValueError):
                m.check_annotations(raw, bounds, {"turns": [dict(turn, **{field: "altered"})]}, p)
        b["automatic"] = 120
        with self.assertRaises(ValueError):
            m.check_annotations(raw, bounds, annotated, p)

    def test_coverage_or_duplicate_order_changed(self):
        self.bind(
            HOME=self.tmp,
            PANEL=self.tmp / "panel",
            DESIGN=self.tmp / "lock",
            REFERENCES=self.tmp / "panel/review-only.json",
        )
        m.PANEL.mkdir()
        (m.HOME / "study-design.md").write_bytes(b"isolated synthetic transfer")
        design = {"spec": self.spec}
        design_sha = self.write(m.DESIGN, design)
        code = {f: m.create(m.HOME / f, b"# mock") for f in ("history.py", "panel.py")}
        code["study-plan.md"] = m.create(m.HOME / "study-plan.md", m.preregistration(design))
        inv = self.write(m.HOME / "inventory.lock.json", {"code": code})
        rows = [
            dict(file=f"{i:02}.flac", text=f"fixture {i}", notes=("note " * 29).strip(), end_ms=200)
            for i in range(1, 25)
        ]
        clips = [
            dict(
                file=t["file"],
                sha256=m.create(m.PANEL / t["file"], t["text"].encode()),
                id=i,
                speaker=i,
                document=i,
                source_sha256=i,
                rendered_pcm_sha256=i,
                end_marks_ms=[200],
            )
            for i, t in enumerate(rows, 1)
        ]
        invited = sorted(
            [c["sha256"] for c in clips],
            key=lambda h: hashlib.sha256(("voice-review-v1|" + h).encode()).digest(),
        )[:5]
        self.write(m.PANEL / "input.json", dict(turns=rows))
        self.write(m.PANEL / "double-listen.json", dict(rule="voice-review-v1|", units=invited))
        self.write(m.REFERENCES, dict(count=24, inventory_sha256=inv, clips=clips))
        self.write(m.PANEL / "coverage.json", {})
        lock = m.PANEL / "panel.lock.json"

        def reseal():
            lock.write_bytes(m.encode({p.name: m.trial.sha(p) for p in m.PANEL.iterdir() if p != lock}))
            return dict(design_sha256=design_sha, inventory_sha256=inv, panel_sha256=m.trial.sha(lock))

        anchor = reseal()
        self.assertEqual(m.panel_identity(anchor)[2], invited)
        (m.PANEL / "double-listen.json").write_bytes(
            m.encode(dict(rule="voice-review-v1|", units=invited[::-1]))
        )
        with self.assertRaises(ValueError):
            m.panel_identity(anchor)
        with self.assertRaisesRegex(ValueError, "second listener"):
            m.panel_identity(reseal())


class Journal(Fixtures):
    def test_complete_missing_or_repeated(self):
        starts, costs = self.windows()
        self.assertEqual(len(starts), 96)
        self.assertEqual(costs["phonon"]["openai"], 48)
        for history in (
            self.history[:-2],
            self.history[2:],
            self.history * 2,
            self.history[1:],
            self.history[::-1],
        ):
            with self.assertRaises(ValueError):
                self.windows(history)

    def test_crashes_never_erase_attempts(self):
        starts, costs = self.windows(self.history[0:1] + self.history[2:])
        self.assertEqual(len(starts), 96)
        self.assertIsNone(costs[starts[0]["arm"]])
        self.assertIsNone(self.windows(self.history[:-1])[1][starts[-1]["arm"]])
        partial, costs = self.windows(self.history[:3], complete=False)
        self.assertEqual(len(partial), 2)
        self.assertEqual(list(costs.values()), [None, None])

    def test_caps_and_ledger_drift(self):
        for side, amount in (
            ("before", -1),
            ("before", 5),
            ("after", m.CAPS["openai"]),
            ("ledger_delta", 0),
        ):
            changed = copy.deepcopy(self.history)
            changed[0 if side == "before" else 1][side]["openai"] = amount
            with self.assertRaises(ValueError):
                self.windows(changed)
        changed = copy.deepcopy(self.history)
        changed[2]["before"] = dict(self.history[2]["before"], deepgram=0)
        with self.assertRaisesRegex(ValueError, "between calls"):
            self.windows(changed)
        with self.assertRaises(ValueError):
            m.ledger_delta({"deepgram": 1}, {"deepgram": 2})

    def test_nested_corruption(self):
        arm = self.arms[0]
        log = [{"state": "planned", "stamp_ns": 1}]
        for i, e in enumerate(self.order, 1):
            if e["arm"] == arm:
                log.extend(
                    dict(state=state, label=e["label"], stamp_ns=4 * i + j)
                    for j, state in enumerate(["started", "recorded"], 1)
                )
        m.check_attempts(arm, log, self.history)
        changed = copy.deepcopy(log)
        changed[1]["stamp_ns"] -= 2
        for bad in [
            changed,
            log[:-1],
            log[:1] + log[3:5] + log[1:3] + log[5:],
            log + log[1:3],
            log + [{"state": "inputs_changed", "stamp_ns": 9999}],
        ]:
            with self.assertRaises(ValueError):
                m.check_attempts(arm, bad, self.history)

    def test_setup_or_partial_crash(self):
        arm, label = self.order[0]["arm"], self.order[0]["label"]
        setup = [
            {"state": "planned"},
            dict(state="setup_failed", offered=label),
            {"state": "interrupted"},
        ]
        partial = [
            {"state": "planned"},
            dict(state="started", label=label),
            dict(state="incomplete_files", label=label),
            {"state": "resume"},
        ]
        for rows in (setup, partial):
            for n, e in enumerate(rows, 3):
                e["stamp_ns"] = n
        failed = [self.history[0], dict(self.history[1], state="failed")]
        m.check_attempts(arm, setup, failed)
        m.check_attempts(arm, partial, self.history[:1])
        with self.assertRaises(ValueError):
            m.check_attempts(arm, partial, self.history[:2])

    def test_audit_unresolved_retained(self):
        self.bind(AUDITS=self.tmp / "audit.jsonl")
        before, after = dict.fromkeys(m.CAPS, 0), dict.fromkeys(m.CAPS, 0)
        after["deepgram"] = 20000
        start = dict(state="start", file="sample.json", before=before, expected=20000)
        end = dict(
            state="failed",
            file="sample.json",
            after=after,
            ledger_delta=m.ledger_delta(before, after),
            transcript=None,
        )
        m.AUDITS.write_bytes(m.encode(start) + m.encode(end))
        self.assertEqual(m.audit_cost(), 20000)
        m.AUDITS.write_bytes(m.encode(start))
        self.assertIsNone(m.audit_cost())
        end["ledger_delta"]["deepgram"] = 0
        m.AUDITS.write_bytes(m.encode(start) + m.encode(end))
        with self.assertRaises(ValueError):
            m.audit_cost()


class SimulatedDispatch(Fixtures):
    """All device, verification, ledger and sealing boundaries are replaced before dispatch."""

    def setUp(self):
        super().setUp()
        self.bind(OUT=self.tmp / "calls", RUN=self.tmp, BLOCKS=self.tmp / "blocks.jsonl")
        self.body = dict(order=self.order[:4], spec=self.spec, plans=self.plans)
        self.journal = {}
        self.args = SimpleNamespace(schedule_sha="ordered", resume=False)
        self.called = []
        self.before = {k: 0 for k in m.CAPS}
        files = m.paths(self.body)
        self.stack.enter_context(
            patch.object(m.trial, "freeze", side_effect=lambda cfg, _: self.plans[self.arm(cfg)])
        )
        self.stack.enter_context(patch.object(m, "totals", side_effect=lambda: dict(self.before)))
        self.check = self.stack.enter_context(patch.object(m, "verify", return_value=None))
        self.stack.enter_context(patch.object(m, "observed", return_value=None))
        self.stack.enter_context(patch.object(m, "close_series", return_value=None))
        self.stack.enter_context(patch.object(m.device, "_run", side_effect=self.fake_device))
        for arm, c in self.cfg.items():
            c.out = files[arm]
            c.out.mkdir(parents=True)
            self.journal[arm] = m.trial.Journal(c, {})

    def arm(self, cfg):
        return next(a for a, f in m.paths(self.body).items() if cfg.out == f)

    async def fake_device(self, selected, rate, route, j):
        label = f"{selected.worker[0]}-{selected.only:02}"
        self.assertEqual(rate, 48000)
        self.assertIs(route, m.device.browser_call)
        self.assertEqual(self.body["order"][len(self.called)], dict(arm=self.arm(selected), label=label))
        self.assertFalse(selected.resume)
        self.assertEqual(m.events_at(m.BLOCKS)[-1]["state"], "start")
        self.called.append(label)
        if len(self.called) == 2:
            raise RuntimeError("synthetic setup failure")
        j.begin(label)
        out = selected.out / (label + ".json")
        self.write(out, {"synthetic": True})
        m.create(out.with_suffix(".flac"), b"unit test placeholder")
        self.before["deepgram"] += 1
        j.saved(out)

    def dispatch(self):
        with m.redirect_stdout(m.io.StringIO()):
            asyncio.run(m.collect(self.args, self.body, {}, self.cfg))

    def test_setup_failure_and_no_repeats(self):
        self.dispatch()
        self.assertEqual(len(self.called), 4)
        self.assertEqual(
            [e["state"] for e in m.events_at(m.BLOCKS)[1::2]],
            ["recorded", "failed", "recorded", "recorded"],
        )
        self.args.resume = True
        self.dispatch()
        self.assertEqual(len(self.called), 4)
        self.assertEqual(len(m.history_digest(self.body, "ordered")[0]), 4)

    def test_orphan_setup_is_retained(self):
        m.paired.mark(
            m.BLOCKS, state="start", schedule="ordered", index=1, before=self.before, **self.order[0]
        )
        self.called.append("crash")
        self.args.resume = True
        self.dispatch()
        self.assertEqual(len(self.called), 4)
        starts, costs = m.windows(self.body, m.events_at(m.BLOCKS), "ordered", complete=True)
        self.assertEqual(len(starts), 4)
        self.assertIsNone(costs[self.order[0]["arm"]])

    def test_source_drift_stops_resume(self):
        self.check.side_effect = [None, ValueError("drift")]
        with self.assertRaisesRegex(ValueError, "drift"):
            self.dispatch()
        self.args.resume = True
        with self.assertRaises(ValueError):
            self.dispatch()
        self.assertEqual(len(self.called), 1)


class Eligibility(Fixtures):
    def test_expected_voice_and_uplink(self):
        for arm in self.arms:
            plan = self.plans[arm]
            s = plan["settings"]
            keys = ("native_end", "text_only", "confirmed_only", "max_drafts")
            common = dict(
                preview_asr=s["preview_asr"], isolated_input=True, experiment={k: s[k] for k in keys}
            )
            if s.get("direct_values"):
                common["experiment"]["direct_values"] = True
            plan["sources"].update(
                {"workers/cloud.py": "a", "workers/tiers.py": "b", "workers/adaptive.py": "c"}
            )
            variant = dict(
                **common, engine_sha256="a", tiers_sha256="b", implementation={"adaptive.py": "c"}
            )
            notes = "test"
            model, tier = m.PROFILES[s["answer_profile"]]
            local = s["strategy"] == "local-voice"
            events = [
                dict(
                    **common,
                    event="config",
                    cloud=True,
                    pcm=True,
                    condition="live",
                    settings=dict(eagerness="high"),
                    stt_url=m.STT_URL,
                    voice="default" if local else m.VOICE,
                    models=[m.STT_MODEL, model, "phonon-31m-en" if local else m.TTS_MODEL],
                    notes_sha256=hashlib.sha256(notes.encode()).hexdigest(),
                    empty_history=True,
                ),
                dict(event="cloud_ready", strategy=s["strategy"], model=model, tier=tier),
                dict(event="stt_connected"),
                dict(event="preview_unavailable"),
                dict(event="pcm_uplink", packet_ms=10),
            ]
            data = dict(
                notes=notes,
                events=events,
                variant=variant,
                rate=48000,
                network=dict(chromium="synthetic", inbound=[[], []]),
            )
            m.observed(data, plan)
            for key, value in (
                ("cloud", False),
                ("empty_history", False),
                ("stt_url", "wrong"),
                ("models", []),
                ("voice", "different"),
            ):
                bad = copy.deepcopy(data)
                bad["events"][0][key] = value
                with self.assertRaises(ValueError):
                    m.observed(bad, plan)
            with self.assertRaises(ValueError):
                m.observed(dict(data, events=events[:-1]), plan)
            with self.assertRaises(ValueError):
                m.observed(dict(data, notes="different"), plan)

    @staticmethod
    def item(gap):
        return dict(
            strict=True,
            low=999,
            high=1001,
            center=1000,
            raw=1000,
            first=48000 + gap,
            end=48000,
            louder=48000 + gap,
            rate=48000,
            aligned=True,
            recorded=True,
            audited=True,
            failures=[],
            heard="x",
            question="y",
            recording="fake",
            unit="sample",
            uid="sample",
            ms=gap / 48,
        )

    rating = dict(
        opening="yes",
        complete="yes",
        safe="yes",
        listened="yes",
        heard="x",
        question="y",
        recording="fake",
        note="heard whole answer",
        clip_sha256="hash",
    )

    def test_zero_and_exclusive_half_second_at_exact_samples(self):
        for gap, strict, center in (
            (-1, False, False),
            (0, False, True),
            (47, False, True),
            (48, True, True),
            (23951, True, True),
            (23952, False, True),
            (23999, False, True),
            (24000, False, False),
        ):
            row = m.outcomes.adjudicate(self.item(gap), self.rating)
            self.assertIs(row["success"], strict)
            self.assertIs(row["central_success"], center)

    def test_adverse_second_listener(self):
        scored, a = m.study_report.grades(
            [self.item(128)],
            {"sample": self.rating},
            {"sample": dict(self.rating, safe="no", note="unsupported")},
        )
        self.assertTrue(scored[0]["first_review_success"])
        self.assertFalse(scored[0]["success"])
        self.assertEqual(a["disagreement"]["safe"], 1)
        with self.assertRaises(ValueError):
            m.study_report.grades([self.item(128)], {"sample": self.rating}, {})

    def test_strict_misses(self):
        for failure in (
            "split_provider_final",
            "provider_retry",
            "incomplete_answer",
            "uncertain_alignment",
            "damaged_audio",
            "incomplete_block",
            "premature_return",
        ):
            self.assertFalse(
                m.outcomes.adjudicate(dict(self.item(128), failures=[failure]), self.rating)["success"]
            )

    def test_group_price_unknown_on_unmatched_evidence(self):
        rows, _ = m.study_report.grades(
            [self.item(128)], {"sample": self.rating}, {"sample": self.rating}
        )
        r = rows[0]
        r.update(cost_verified=True, ledger_delta=dict.fromkeys(m.CAPS, 2), automatic=1000)
        self.assertEqual(m.support(rows)["per_success_micros"], 6)
        with self.assertRaisesRegex(ValueError, "totals"):
            m.support(rows, expected=dict.fromkeys(m.CAPS, 3))
        self.assertNotIn("total_micros", m.support(rows, expected=None))
        r["cost_verified"] = False
        self.assertNotIn("total_micros", m.support(rows))

    def test_direction_and_worker_pairing(self):
        arms = {}
        for i, arm in enumerate(self.arms):
            arms[arm] = [
                dict(unit=f"{k:02}", worker=w, success=bool(i or k > 0))
                for k in range(m.N)
                for w in m.WORKERS
            ]
        result = m.outcomes.paired(*arms.values())
        self.assertEqual(
            [result[k] for k in ("offered", "units", "wins", "losses", "ties")], [48, 24, 2, 0, 46]
        )
        self.assertAlmostEqual(result["delta"], 1 / 24)
        with self.assertRaises(ValueError):
            m.outcomes.paired(arms[self.arms[0]], arms[self.arms[1]][1:])


if __name__ == "__main__":
    unittest.main()
