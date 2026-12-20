"""No credentials or network. Exercise the real meter on a temporary database."""

import base64
import csv
import itertools
import json
from collections import Counter
from contextlib import nullcontext
from types import SimpleNamespace
from zipfile import ZipFile

import numpy as np
import pytest

from bench import flash_pauses as probe
from bench.hear import group


def test_plan_and_order():
    offers = probe.schedule()
    assert offers == probe.schedule()
    assert list(range(1, 149)) == [r["seq"] for r in offers]
    warm = [r for r in offers if r["warmup"]]
    assert [r["language"] for r in warm] == ["unspecified", "en", "en", "unspecified"]
    assert len(probe.QUESTIONS) == len(probe.CONTROLS) == 12
    assert len(probe.TARGETS) == len(set(probe.TARGETS)) == 25
    a, b = ([r for r in offers if r["block"] == block and not r["warmup"]] for block in (1, 2))
    assert len(a) == len(b) == 72
    for left, right in zip(a, reversed(b), strict=True):
        for k in ("item", "language", "form", "text"):
            assert left[k] == right[k]
    assert len({(r["item"], r["language"], r["form"]) for r in a}) == 72
    assert all(r["units"] == len(r["text"]) + 2 for r in offers)
    assert all(("—" in r["text"]) == (r["item"] <= 12 and r["form"] == "original") for r in a)
    assert probe.plan()["planned_micros"] == sum(r["units"] * 180 for r in offers) == 1177200


@pytest.mark.parametrize(
    "source",
    [
        "five-six",
        "a–b",
        "minus −3",
        "3—7",
        "ring — blue",
        "a—",
        "b—2",
        "a— blue",
        "a!—blue",
        "a—#b",
    ],
)
def test_preserve_nontargets(source):
    assert source == probe.comma(source)


def test_prompt_is_word_preserving():
    assert probe.comma("Color—blue or green?") == "Color, blue or green?"
    for text in probe.TARGETS:
        spoken = probe.comma(text)
        assert spoken == probe.comma(spoken)
        assert spoken.replace(", ", "—") == text


def test_billing_guard(tmp_path):
    for action in ("plan", "score", "export"):
        with pytest.raises(ValueError, match="paid"):
            probe.main(tmp_path, action, paid=True)
    with pytest.raises(ValueError, match="paid"):
        probe.main(tmp_path, "run")


@pytest.fixture
def fake(tmp_path, monkeypatch):
    state = SimpleNamespace(
        sent=[],
        clients=[],
        failed=None,
        active=0,
        reconnect=None,
        ledger=tmp_path / "db" / "costs.sqlite",
    )

    tick = itertools.count(1000, 2).__next__

    class Voice(probe.Flash):
        def __init__(self, session, trace, meter):
            self.trace, self.meter = trace, meter
            self.channel = SimpleNamespace(ws=None, params={}, request=self.request)
            self.meter.admission.clock = tick
            state.clients.append(self)

        async def close(self):
            self.channel.ws.closed = True

        async def request(self, text, *, before_send):
            assert self.channel.admission is self.meter.admission
            assert state.active == 0
            seq = len(state.sent) + 1
            if not self.channel.ws or state.reconnect == seq:
                self.channel.ws = SimpleNamespace(closed=False)
            permit = self.channel.admission.request("elevenlabs")
            try:
                state.active += 1
                before_send()
                self.trace.log("provider_sent", provider="elevenlabs")
                state.sent.append((self.channel.params.get("language_code"), text))
                if state.failed == seq:
                    raise RuntimeError("Simulated failure, this string must stay private")
                wave = (np.sin(np.arange(2400) * seq * 0.002) * 3000).astype("<i2")
                yield {"audio": base64.b64encode(wave.tobytes()).decode("ascii")}
            finally:
                state.active -= 1
                permit.finish(certain=state.failed != seq)

    monkeypatch.setattr(probe, "LEDGER", state.ledger)
    monkeypatch.setattr(probe, "Flash", Voice)
    monkeypatch.setattr(probe, "aiohttp", SimpleNamespace(ClientSession=nullcontext))
    state.trial = tmp_path / "test"
    state.panel = tmp_path / "panel"
    probe.main(state.trial, "plan")
    return state


def test_cap_preflight(fake):
    fake.ledger.parent.mkdir()
    with probe.RecordedMeter(fake.ledger, probe.Trace()).db as db:
        db.execute("INSERT INTO fees VALUES (?, ?, ?, ?)", ("elevenlabs", 48822800, "test", 0))
    db.close()
    with pytest.raises(RuntimeError, match="Insufficient"):
        probe.main(fake.trial, "run", paid=True)
    assert not fake.sent and not fake.clients


def read(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def responses(fake):
    rows = read(fake.panel / "review.csv")
    for r in rows:
        r.update(dict.fromkeys(probe.ERRORS, "no"), listened="yes", note="Synthetic test only.")
    return rows


def test_readback(fake, tmp_path):
    probe.main(fake.trial, "run", paid=True)
    assert len(fake.clients) == 4 and len(fake.sent) == 148
    assert all(v.channel.ws.closed for v in fake.clients)
    assert fake.sent == [
        (r["language"] if r["language"] == "en" else None, r["text"]) for r in probe.schedule()
    ]
    with pytest.raises(FileExistsError):
        probe.main(fake.trial, "run", paid=True)
    probe.main(fake.trial, "export", panel=fake.panel)
    rows = responses(fake)
    assert len(rows) == len({r["uid"] for r in rows}) == 144
    assert all(not r["heard"] and "—" not in r["question"] for r in rows)
    assert Counter(r["question"] for r in rows) == Counter(
        {probe.comma(t): 8 if "—" in t else 4 for t in probe.TARGETS[1:]}
    )
    preview, samples = group(fake.panel, 1, 3)
    assert preview and samples.any()
    rows[0]["insertion"] = "yes"
    probe.save(fake.panel / "graded.csv", rows)
    out = tmp_path / "out"
    probe.main(fake.trial, "score", panel=fake.panel, dest=out)
    offers = read(out / "offers.csv")
    assert len(offers) == 148 and sum(int(r["micros"]) for r in offers) == 1177200
    assert sum(r["accepted"] == "True" for r in offers) == 143
    summary = read(out / "summary.csv")
    assert len(summary) == 18 and sum(int(r["insertion"]) for r in summary) == 2
    changes = read(out / "changes.csv")
    assert len(changes) == 15 and all(
        int(r["gained"]) + int(r["lost"]) + int(r["ties"]) == int(r["pairs"]) for r in changes
    )
    with ZipFile(out / "method.zip") as z:
        assert all(probe.digest(z.read(k)) == v for k, v in probe.plan()["sources"].items())


def fail(fake):
    fake.failed = 5
    with pytest.raises(RuntimeError, match="Unfinished"):
        probe.main(fake.trial, "run", paid=True)
    assert len(fake.sent) == 5
    assert "Simulated failure" not in (fake.trial / "offers.jsonl").read_text()
    probe.main(fake.trial, "export", panel=fake.panel)


def test_error_keeps_reservations_and_all_offers(fake, tmp_path):
    fail(fake)
    probe.save(fake.panel / "graded.csv", responses(fake))
    probe.main(fake.trial, "score", panel=fake.panel, dest=tmp_path / "out")
    rows = read(tmp_path / "out/offers.csv")
    assert Counter(r["state"] for r in rows) == dict(failed=1, recorded=4, unsent=143)
    assert rows[4]["accepted"] == "False" and rows[5]["accepted"] == "False"
    assert sum(int(r["micros"]) for r in rows) == sum(o["units"] for o in probe.schedule()[:5]) * 180


@pytest.mark.parametrize(
    "field,value",
    [
        ("question", "Changed"),
        ("listened", "no"),
        ("insertion", ""),
        ("omission", "maybe"),
        ("note", " "),
    ],
)
def test_incomplete_or_changed_review(fake, tmp_path, field, value):
    fail(fake)
    rows = responses(fake)
    rows[0][field] = value
    probe.save(fake.panel / "graded.csv", rows)
    with pytest.raises(ValueError, match="review"):
        probe.main(fake.trial, "score", panel=fake.panel, dest=tmp_path / "out")


@pytest.mark.parametrize("target", ["clip", "original", "journal", "plan"])
def test_tampered(fake, tmp_path, target):
    fail(fake)
    rows = responses(fake)
    probe.save(fake.panel / "graded.csv", rows)
    path = {
        "clip": fake.panel / (rows[0]["uid"] + ".flac"),
        "original": fake.trial / "take-003.flac",
        "journal": fake.trial / "offers.jsonl",
        "plan": fake.trial / "plan.json",
    }[target]
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError):
        probe.main(fake.trial, "score", panel=fake.panel, dest=tmp_path / "out")


def test_no_replacement_after_reconnect(fake):
    fake.reconnect = 3
    with pytest.raises(RuntimeError, match="Unfinished"):
        probe.main(fake.trial, "run", paid=True)
    assert len(fake.sent) == 3
    assert json.loads((fake.trial / "receipt.json").read_text())["complete"] is False
