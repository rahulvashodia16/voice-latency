"""Small private fixtures only. No provider, real speech, speech generator or benchmark data."""

import csv
import json
import time
import wave
from unittest.mock import MagicMock

import pytest

from bench import vocabulary_marks as marks
from bench import vocabulary_material as source
from bench import vocabulary_review as review


@pytest.fixture
def bank(tmp_path, monkeypatch):
    private = tmp_path / "private"
    private.mkdir()
    catalog = tmp_path / "catalog.txt"
    catalog.write_text("Alpha\nBravo\nDelta\n")
    source.save(
        private / "catalog.lock.json",
        dict(
            catalog_sha256=source.digest(catalog),
            terms=3,
            seed=13,
            strategy="assisted",
            voices={"Local": "test"},
        ),
    )
    source.save(
        private / "rules.json", dict(seed=13, setup="assisted", rate_words_per_minute=170, clips=12)
    )
    fields = {
        "direct": "Alpha",
        "correction": "Bravo",
        "confusable": "Alba",
        "quantity": "sixteen",
        "time": "five thirty",
        "polarity": "do not open",
    }
    lines = ["voice|group|field|prior|sentence"]
    for group, count in source.QUOTAS.items():
        target = fields[group]
        old = "Alpha" if group == "correction" else ""
        intro = "Alpha, sorry, use " if old else ""
        for i in range(count):
            lines.append(f"Local|{group}|{target}|{old}|{intro}{target} for item {chr(65 + i)}.")
    source.save(private / "prompts.psv", "\n".join(lines))

    def render(target, *_):
        scale = int(target.stem[-2:]) + 200
        with wave.open(str(target), "wb") as audio:
            audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            audio.writeframes(
                (scale.to_bytes(2, "little") + (-scale).to_bytes(2, "little", signed=True)) * 8000
            )

    monkeypatch.setattr(source, "render", render)
    monkeypatch.setattr(source.subprocess, "run", MagicMock(side_effect=AssertionError("Offline only")))
    monkeypatch.setattr(source.os, "umask", lambda _: 0)
    source.build(tmp_path)
    return tmp_path


def marked(root):
    refs, _ = marks.verify(root)
    template = root / "listen/template.csv"
    sheet = list(csv.DictReader(template.read_text().splitlines()))
    for row in sheet:
        row["end_sample"] = 12000
    filled = root / "listen/marks.csv"
    filled.write_text(review.csv_text(sheet))
    marks.seal(root, filled, refs)
    return refs


def mock_records(refs):
    from bench.vocabulary_probe import schedule

    order = schedule(refs, 13)
    records = [
        dict(
            state="schedule",
            seed=13,
            strategy="assisted",
            model="flux-general-en",
            lead_ms=320,
            tail_ms=2400,
            drain_ms=300,
            term_count=3,
            order=order,
            source_sha256={k: r["source_sha256"] for k, r in refs.items()},
        )
    ]
    for i, spec in enumerate(order):
        ref = refs[spec["pcm"]]
        begin = dict(**spec, state="started", ordinal=i, started=time.time() + i)
        text = ref["sentence"]
        if ref["group"] == "direct" and not spec["enabled"]:
            text = "Alba"
        if ref["group"] == "confusable" and spec["enabled"]:
            text = "Alpha"
        final = dict(text=text, received_ms=1150 + 10 * spec["enabled"], trigger="model")
        result = dict(
            **begin,
            ready_ms=210,
            peak_slip_ms=1,
            source_end_ms=1320,
            certain_close=True,
            reserved_micros=20000,
            offset_ms=0,
            models=["flux-general-en-v1.0"],
            finals=[final],
        )
        result["state"] = "recorded"
        if spec["enabled"]:
            result.update(acknowledged=True, configure_ms=42)
        records.extend([begin, result])
    return records


def replay(root, records):
    path = root / "mock.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return path


def test_immutable_bank_and_blind_endpoints(bank):
    refs = marked(bank)
    assert len(refs) == 12
    assert {p.suffix for p in (bank / "audio").iterdir()} == {".wav"}
    assert "Alpha" not in (bank / "listen/template.csv").read_text()
    with pytest.raises(FileExistsError):
        marks.seal(bank, bank / "listen/marks.csv", refs)
    with pytest.raises(ValueError, match="sealed"):
        source.build(bank, resume=True)
    (bank / "audio" / "unrelated.json").write_text("{}")
    with pytest.raises(ValueError, match="Unexpected"):
        marks.verify(bank)


@pytest.mark.parametrize("issue", ["missing", "range", "duplicate", "hash"])
def test_seal_rejects_mismatched_or_missing_marks(bank, issue):
    refs, _ = marks.verify(bank)
    rows = list(csv.DictReader((bank / "listen/template.csv").read_text().splitlines()))
    for row in rows:
        row["end_sample"] = "15000"
    if issue == "missing":
        rows.pop()
    elif issue == "range":
        rows[0]["end_sample"] = "16001"
    elif issue == "duplicate":
        rows[1] = rows[0]
    else:
        rows[0]["source_sha256"] = "changed"
    path = bank / "annotations.csv"
    path.write_text(review.csv_text(rows))
    with pytest.raises(ValueError):
        marks.seal(bank, path, refs)
    assert not (bank / "private/marks.lock.json").exists()


def test_blind_review_scoring_and_paired_timing(bank):
    path = replay(bank, mock_records(marked(bank)))
    blind = bank / "blind.csv"
    review.run(bank, path, "blind", blind)
    sheet = list(csv.DictReader(blind.read_text().splitlines()))
    assert len(sheet) == 19  # 12 distinct clips and 7 changed transcripts.
    assert set(sheet[0]) == {
        "id",
        "reference",
        "current",
        "superseded",
        "heard",
        "correct",
        "harmful",
        "notes",
    }
    for row in sheet:
        good = json.loads(row["heard"]) == [row["reference"]]
        row.update(correct="yes" if good else "no", harmful="no" if good else "yes")
    grades = bank / "grades.csv"
    grades.write_text(review.csv_text(sheet))
    out = bank / "report"
    review.run(bank, path, "score", out, grades)
    result = json.loads((out / "summary.json").read_text())
    assert result["status"] == "descriptive" and result["attempted"] == 24
    groups = result["groups"]
    assert groups["catalog"]["paired"]["strict"] == dict(wins=4, losses=0, ties=2)
    assert groups["confusable"]["paired"]["reviewed"] == dict(wins=0, losses=3, ties=0)
    assert groups["overall"]["disabled"]["endpoint_ms"] == dict(n=12, p50=80, p95=80)
    assert groups["overall"]["paired"]["endpoint_ms"] == dict(n=12, p50=10, p95=10)
    assert groups["confusable"]["enabled"]["inserted"] == 3
    assert groups["neutral"]["enabled"]["strict"] == 3
    assert "Alpha" not in (out / "report.md").read_text() + (out / "offers.csv").read_text()
    sheet[0]["heard"] = "edited"
    grades.write_text(review.csv_text(sheet))
    with pytest.raises(ValueError, match="edited"):
        review.run(bank, path, "score", bank / "second-report", grades)


@pytest.mark.parametrize(
    "reason", ["seed", "reorder", "dup", "time", "ack", "signed-source", "offset", "clip-end"]
)
def test_changed_replay_is_never_accepted(bank, reason):
    events = mock_records(marked(bank))
    if reason == "seed":
        events[0]["seed"] += 1
    elif reason == "reorder":
        events[1], events[3] = events[3], events[1]
    elif reason == "dup":
        events.extend(events[-2:])
    elif reason == "time":
        events[1]["started"] = 0
    elif reason == "ack":
        next(row for row in events[2::2] if row["enabled"])["acknowledged"] = False
    elif reason == "signed-source":
        events[0]["source_sha256"][events[1]["pcm"]] = "changed"
    elif reason == "offset":
        events[2]["offset_ms"] = 40
    else:
        events[2]["source_end_ms"] += 1
    with pytest.raises(ValueError):
        review.load(bank, replay(bank, events))


@pytest.mark.parametrize("state", ["failed", "interrupted", "unstarted"])
def test_incomplete_schedule_remains_visible_without_selecting_successes(bank, state):
    events = mock_records(marked(bank))
    if state == "failed":
        events[4]["state"] = "failed"
        events = events[:5]
    elif state == "interrupted":
        events = events[:4]
    else:
        events = events[:1]
    review.run(bank, replay(bank, events), "score", bank / "partial")
    report = json.loads((bank / "partial/summary.json").read_text())
    assert report["status"] == "inconclusive"
    assert report["unstarted"] == (24 if state == "unstarted" else 22)
    if state != "unstarted":
        overall = report["groups"]["overall"]
        assert overall["enabled"]["failed"] + overall["disabled"]["failed"] == 1
    assert "inconclusive" in (bank / "partial/report.md").read_text()


@pytest.mark.parametrize("kind", ["missing", "split", "empty", "manual"])
def test_native_single_endpoint_required_even_when_grader_would_accept(kind):
    ref = dict(file="a.wav", voice="test", group="direct", sentence="Alpha", field="Alpha", prior="")
    row = dict(
        state="recorded", enabled=True, pcm="unused", finals=[dict(text="Alpha", received_ms=500)]
    )
    if kind == "missing":
        row["finals"] = []
    elif kind == "split":
        row["finals"].append(dict(text="Alpha", received_ms=600))
    elif kind == "empty":
        row["finals"][0]["text"] = ""
    else:
        row["finals"][0]["trigger"] = "manual"
    score = review.score_offer(
        row, ref, {"alpha"}, {"alpha"}, 8000, {review.identifier(row): (True, False)}
    )
    assert not score["reviewed"] and not score["strict"]
    if kind in ("missing", "empty"):
        assert score["word_edits"] == 1
    if kind in ("missing", "split"):
        assert score["endpoint_ms"] is None
    else:
        assert score["endpoint_ms"] == -320


@pytest.mark.parametrize(
    ("heard", "qualifies"),
    [
        ("Alpha, sorry, make that Bravo.", True),
        ("Bravo", True),
        ("bravo!", True),
        ("Alpha Bravo", False),
        ("Alpha", False),
        ("Bravo, I meant Alpha", False),
        ("Bravo and Delta", False),
        ("bravado", False),
    ],
)
def test_strict_correction_preserves_current_field(heard, qualifies):
    ref = dict(group="correction", field="Bravo", prior="Alpha")
    assert review.strict_field(ref, review.tokens(heard), {"alpha", "bravo", "delta"}) is qualifies


@pytest.mark.parametrize(
    ("group", "field", "heard", "qualifies"),
    [
        ("time", "seven thirty", "At 7:30.", True),
        ("time", "seven thirty", "At 7:31.", False),
        ("time", "seven thirty", "Not 7:30.", False),
        ("quantity", "sixteen", "16 filters", True),
        ("quantity", "sixteen", "I need 16 or 17.", False),
        ("polarity", "do not move", "Please don’t move it.", True),
        ("polarity", "do not move", "Please move it.", False),
        ("polarity", "do not move", "Do not move Alpha.", False),
    ],
)
def test_controls_do_not_lose_polarity_or_numbers(group, field, heard, qualifies):
    ref = dict(group=group, field=field, prior="")
    assert review.strict_field(ref, review.tokens(heard), {"alpha"}) is qualifies


def test_nearest_rank_and_zero_observations():
    assert review.distribution([None, 1, 3, 2, 8]) == dict(n=4, p50=2.5, p95=8)
    assert review.distribution([None]) == dict(n=0, p50=None, p95=None)
    assert review.distribution(range(1, 21))["p95"] == 19
