"""Validate the review package without provider credentials or raw recordings."""

import csv
import json
from collections import Counter
from itertools import pairwise

import pytest
import soundfile as sf

from bench.dialogue import check
from bench.export import DEST
from bench.fixtures import FIXTURES
from bench.run import ROOT, digest
from bench.scoring import on_time, speech_regions

pytestmark = pytest.mark.skipif(
    not (DEST / "dashboard.json").exists(), reason="export the results first"
)


def table(name):
    with (DEST / name).open() as src:
        return list(csv.DictReader(src))


def test_public_tables_keep_every_trial_including_failures():
    attempts = table("attempts.csv")
    keys = {r["trial_id"] for r in attempts}
    assert len(keys) == len(attempts)
    expected = set()
    for path in (DEST / "manifests").glob("*.json"):
        m = json.loads(path.read_text())
        expected.update(r["trial_id"] for r in m["plan"])
        for field in ("locks", "worker_code", "caller_code"):
            for name, sha in m.get(field, {}).items():
                snapshots = (DEST / "revisions").glob("**/" + name + ".txt")
                assert digest(ROOT / name) == sha or any(digest(s) == sha for s in snapshots), name
    assert keys == expected == {r["trial_id"] for r in table("turns.csv")}
    inputs = {p.stem: digest(p) for p in FIXTURES.glob("*.wav")}
    generations = Counter(r["trial_id"] for r in table("generations.csv"))
    for row in attempts:
        assert inputs[row["clip_id"]] == row["input_sha256"]
        assert int(row["requests"]) == generations[row["trial_id"]]
        delay = float(row["first_content_ms"]) if row["first_content_ms"] else None
        assert (row["passed"] == "True") == on_time(delay, row["valid"] == "True")
        assert row["session_id"] in ("", "session-" + row["trial_id"])


def test_telephone_evidence_and_dynamic_conversations():
    attempts = table("attempts.csv")
    calls = [r for r in attempts if r["phase"] == "sip_eagerness"]
    if calls:
        assert all(r["accepted_eagerness"] == r["semantic_vad_eagerness"] for r in calls)
        assert all(r["auth"] == r["bye_ok"] == "True" and r["codec"] == "PCMU" for r in calls)
    for view in json.loads((DEST / "dashboard.json").read_text()):
        for call in view.get("dialogues", []):
            path = DEST / "audio" / (call["id"] + ".wav")
            record = json.loads(path.with_suffix(".json").read_text())
            assert (
                record["synthetic"] and record["complete"] and record["recording_sha256"] == digest(path)
            )
            pcm, rate = sf.read(path, dtype="int16")
            assert rate == 8000 and len(pcm) == record["samples"]
            check(pcm, record)
            assert [t["gap"] for t in call["turns"]] == [t["first_audio_ms"] for t in record["turns"]]


def test_live_demo_replies_match_the_stereo_recordings():
    folder = DEST / "live-demo"
    calls = json.loads((folder / "calls.json").read_text())
    assert {c["worker"] for c in calls} == {"livekit", "pipecat"}
    for call in calls:
        path = DEST / (call["id"] + ".flac")
        assert digest(path) == call["sha256"]
        pcm, rate = sf.read(path, dtype="int16")
        assert rate == 48000 and len(pcm) / rate > 60
        assert round(len(pcm) / rate, 2) == call["seconds"]
        caller = []
        for start, end in speech_regions(pcm[:, 0], rate, floor=0.0018):
            if caller and start - caller[-1][1] < rate:
                caller[-1][1] = end
            else:
                caller.append([start, end])
        replies = speech_regions(pcm[:, 1], rate)
        assert len(caller) == len(call["turns"]) == 8
        assert any(a < caller[6][0] < b for a, b in replies)
        for i, (start, end) in enumerate(caller):
            stop = caller[i + 1][0] if i + 1 < len(caller) else len(pcm)
            # Exclude audio already playing when the caller interrupts.
            first = next(a for a, _ in replies if start <= a < stop)
            turn = call["turns"][i]
            assert turn["start"] <= start / rate <= first / rate <= turn["end"]
            assert round((first - end) * 1000 / rate) == turn["gap"]
    pcm, rate = sf.read(folder / "pause.flac", dtype="int16")
    assert len(pcm) > rate * 130
    for channel in pcm.T:
        regions = speech_regions(channel, rate)
        assert regions[-1][0] > rate * 120
        assert max(b[0] - a[1] for a, b in pairwise(regions)) > rate * 69


def test_every_preview_matches_its_measurement():
    rows = {r["trial_id"]: r for r in table("attempts.csv")}
    for path in (DEST / "audio").glob("*.wav"):
        assert digest(path) == rows[path.stem]["stereo_sha256"]
    sections = json.loads((DEST / "dashboard.json").read_text())
    for section in sections:
        attempts = [r for r in rows.values() if r["phase"] == section["phase"]]
        assert sum(group["attempts"] for group in section["rows"]) == len(attempts)
        for key in ("valid", "passed", "early"):
            assert sum(group[key] for group in section["rows"]) == sum(
                r[key] == "True" for r in attempts
            )
        for item in section["trials"]:
            row = rows[item["id"]]
            path = DEST / "audio" / (item["id"] + ".wav")
            audio, sr = sf.read(path, dtype="int16")
            onset = speech_regions(audio[:, 1], sr)[0][0]
            assert onset == int(row["onset_frame"])
            assert item["gap"] == round(1000 * (onset - int(row["input_end_frame"])) / sr, 3)


@pytest.mark.skipif(not (DEST / "live-check.json").is_file(), reason="optional interface checks")
def test_downloaded_interface_audio_matches_first_audio():
    fixtures = json.loads((FIXTURES / "extra.json").read_text())
    calls = json.loads((DEST / "live-check.json").read_text())
    assert {c["worker"] for c in calls} == {"livekit", "pipecat"}
    for call in calls:
        path = DEST / "interface" / (call["worker"] + ".wav")
        audio, sr = sf.read(path, dtype="int16")
        assert sr == call["rate"] == 48000 and audio.shape[1] == 2
        reference, rate = sf.read(FIXTURES / (call["clip"] + ".wav"), dtype="int16")
        assert rate == sr
        start = round(0.85 * sr)
        end = fixtures[call["clip"]]["end"]
        assert abs(audio[start : start + end, 0].astype(int) - reference[:end]).max() <= 1
        onset = speech_regions(audio[:, 1], sr)[0][0]
        assert round((onset - start - end) * 1000 / sr) == call["first_audio_ms"]
