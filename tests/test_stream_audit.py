"""Exercise the actual replay writer with a synthetic, non-decoding block."""

import asyncio
import csv
import json
import zipfile
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from bench import stream_audit as audit
from bench import stream_comparison as replay

OUT = Path("tables")
SECRET = "unpublished-sentence"


def event(frame, packet, text=""):
    return dict(
        sample=512 * frame - 8000,
        sent_samples=320 * packet - 8000,
        at_ms=20 * packet - 499.9,
        content=text,
        event="partial" if text else "start",
    )


async def synthetic_block(spec, data, turns, log):
    mode, block = spec["mode"], spec["block"]
    for j, i in enumerate(spec["order"]):
        # The streaming start can precede a result triggered by an older buffered frame.
        # One extra gain occurs only in the forward order.
        ok = (i == 1 or (i == 3 and block <= 4)) if mode == "nemotron" else i == 0
        events = [
            event(31, 50) if mode == "nemotron" else event(16, 26),
            event(24, 50, SECRET if ok else "wrong"),
        ]
        diag = []
        enabled = True
        if mode == "zipformer":
            if j == 0:
                diag = [dict(event="preview_dropped", reason="lag", lag_ms=465)]
            if j == len(data) - 1:
                enabled = False
                diag = [dict(event="preview_disconnected", reason="backpressure")]
            if i == 2:
                events = []
        elif mode == "nemotron" and i == 2:
            events = [event(16, 26), event(24, 40, SECRET), event(62, 100, "late")]
        elif mode == "v2-long" and j == 0:
            diag = [dict(event="preview_redecode", sample=512 * 24, recovered=True)]
        replay.durable(
            log,
            dict(
                block=block,
                id=i + 1,
                mode=mode,
                enabled=enabled,
                slip_ms=0.4,
                samples=data[i][1],
                end_ms=turns[i]["end_ms"],
                load=2,
                diagnostics=diag,
                events=events,
            ),
        )
    return dict(
        block=block,
        mode=mode,
        cpu_s=1.5,
        startup_ms=100,
        wall_s=3 * len(data),
        max_slip_ms=0.4,
        disabled=int(mode == "zipformer"),
        load=2,
    )


@pytest.fixture
def make_group(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    src = Path("bench/fake.py")
    src.parent.mkdir()
    src.write_text("# sample source")
    monkeypatch.setattr(replay, "FILES", (src,))
    monkeypatch.setattr(replay, "dependencies", lambda: [src])
    monkeypatch.setattr(replay, "block", synthetic_block)

    def make(source="voice1", codec="PCM"):
        manifest = replay.SOURCES[source]
        manifest.parent.mkdir(parents=True, exist_ok=True)
        turns, historical = [], []
        for i in range(1, audit.COUNTS[source] + 1):
            path = manifest.parent / f"private-name-{i}.wav"
            sf.write(path, np.full(16000, i, dtype="int16"), 16000)
            turns.append(dict(file=path.name, text=SECRET, end_ms=800))
            historical.append(
                dict(
                    system="regional-en",
                    index=i,
                    source=path.name,
                    sha256=replay.sha(path),
                    transcript=SECRET,
                    events=[dict(event="EndOfTurn", text=SECRET)],
                )
            )
        manifest.write_text(json.dumps(dict(turns=turns)))
        if (source, codec) == ("public", "PCM"):
            for path, subset in zip(replay.LOGS, (historical[:1], historical[1:]), strict=True):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("".join(json.dumps(r) + "\n" for r in subset))
        folder = Path(f"runs/stream-{source}-{codec}-01")
        asyncio.run(replay.run(source, codec, folder))
        return folder

    return make


def table(name):
    with (OUT / name).open(newline="") as f:
        return list(csv.DictReader(f))


def test_partial_coverage_and_paired_failures(make_group):
    runs = [make_group("voice1", "PCMU"), make_group()]
    report = audit.audit(OUT, runs)
    assert report["attempts"] == 160 and report["scheduled"] == 1776 and len(report["missing"]) == 8
    assert audit.audit(OUT, runs[::-1], check=True) == report
    assert set(p.name for p in OUT.iterdir()) == {*audit.PUBLIC, "provenance.json"}
    for path in OUT.iterdir():
        for value in (SECRET, "wrong", "private-name", "input.json", str(Path.cwd())):
            assert value not in path.read_text()
    rows = table("summary.csv")
    assert len(rows) == 24 and len(table("blocks.csv")) == 16
    for row in rows:
        k = 2 if row["order"] == "all" else 1
        assert int(row["n"]) == 10 * k and float(row["cpu_s"]) == 1.5 * k
        assert row["primary_early"] == ""
        if row["mode"] == "zipformer":
            assert all(int(row[name]) == k for name in ("disabled", "drops", "no_start", "no_text"))
        if row["mode"] == "nemotron":
            assert int(row["revised"]) == k
            assert int(row["stable_end"]) == k + (row["order"] != "reverse")
        if row["mode"] == "v2-long":
            assert int(row["recovered"]) == k
    pairs = [p for p in table("paired.csv") if p["metric"] == "stable_end" and p["mode"] == "nemotron"]
    assert len(pairs) == 12 and {r["control"] for r in pairs} == {"v2-retry", "v2-long"}
    for p in pairs:
        both = p["order"] == "all"
        assert int(p["wins"]) == {"forward": 2, "reverse": 1, "all": 3}[p["order"]]
        assert p["losses"] == ("2" if both else "1")
        assert p["won_both_directions"] == p["lost_both_directions"] == ("1" if both else "")
        assert int(p["neither"]) + int(p["wins"]) + int(p["losses"]) + int(p["both"]) == int(p["n"])


def test_all_groups_default_to_both_orders_and_both_codecs(make_group, monkeypatch):
    # A short artificial corpus exercises the full matrix without real recordings.
    monkeypatch.setattr(audit, "COUNTS", dict.fromkeys(audit.COUNTS, 4))
    for source, codec in audit.RUNS.values():
        make_group(source, codec)
    report = audit.audit(OUT)
    assert not report["missing"] and report["scheduled"] == report["attempts"] == 320
    assert len(table("summary.csv")) == 120 and len(table("blocks.csv")) == 80
    assert audit.audit(OUT, check=True) == report


def test_public_uses_matched_historical_finals(make_group):
    group = make_group("public")
    audit.audit(OUT, [group])
    assert any(p["metric"] == "primary_early" for p in table("paired.csv"))
    replay.LOGS[0].write_text("")
    with pytest.raises(ValueError, match="Missing regional"):
        audit.audit(OUT, [group], check=True)


@pytest.mark.parametrize(
    "case,reason",
    [
        ("schedule", "Changed plan"),
        ("decoder", "Changed plan"),
        ("stream", "Changed plan"),
        ("source", "Source snapshot"),
        ("audio", "Changed plan"),
        ("row", "trial order"),
        ("clock", "receipt time"),
        ("clock_late", "receipt time"),
        ("stale", "stale"),
        ("future", "Impossible"),
        ("frame", "VAD clock"),
        ("sent", "packet"),
        ("retry", "retry"),
        ("health", "recording health"),
        ("runtime", "runtime log"),
        ("mark", "timing mark"),
        ("mode", "trial order"),
        ("private_csv", "Changed paired"),
        ("public_csv", "Published summary"),
        ("stage", "Published provenance"),
        ("extra_file", "public file set"),
        ("metadata", "runtime log"),
    ],
)
def test_refuse_changed_evidence(make_group, case, reason):
    group = make_group()
    check = case in ("stage", "public_csv", "extra_file")
    if check:
        audit.audit(OUT, [group])
    plan_file = group / "plan.json"
    plan = json.loads(plan_file.read_text())
    log = group / "observed.jsonl"
    rows = audit.lines(log)
    if case == "schedule":
        plan["blocks"][0]["order"].reverse()
    elif case == "decoder":
        plan["decoders"]["nemotron"] = [176, 1]
    elif case == "stream":
        plan["stream"][0] = "0" * 64
    elif case == "source":
        with zipfile.ZipFile(group / "source.zip", "w") as z:
            z.writestr("bench/fake.py", "changed")
        plan["source_digest"] = replay.sha(group / "source.zip")
    elif case == "audio":
        path = replay.SOURCES["voice1"].parent / "private-name-1.wav"
        sf.write(path, np.full(16000, 4, dtype="int16"), 16000)
    elif case == "row":
        rows[1] = rows[0]
    elif case == "mode":
        rows[0]["mode"] = "zipformer"
    elif case == "mark":
        rows[0]["end_ms"] = 700
    elif case == "retry":
        rows[0]["diagnostics"][0]["sample"] = 512 * 500
    elif case == "frame":
        rows[0]["events"][1]["sample"] -= 1
    elif case == "sent":
        rows[0]["events"][1]["sent_samples"] += 1
    elif case == "clock":
        rows[0]["events"][0]["at_ms"] = 0
    elif case == "clock_late":
        rows[0]["events"][0]["at_ms"] = 41
    elif case == "stale":
        rows[0]["events"][0] = event(16, 36)
    elif case == "future":
        rows[0]["events"][0] = event(17, 26)
    elif case == "health":
        rows[0]["load"] = float("nan")
    elif case in ("runtime", "metadata"):
        log = group / "runtime.jsonl"
        rows = audit.lines(log)
        if case == "runtime":
            rows[0]["wall_s"] = 0.5
        else:
            rows[0]["personal"] = SECRET
    elif case == "private_csv":
        (group / "paired.csv").write_text("different")
    elif case == "public_csv":
        (OUT / "summary.csv").write_text("different")
    elif case == "stage":
        rows[1]["events"][1]["at_ms"] += 0.01  # A miss. Only the log hash changes.
    elif case == "extra_file":
        (OUT / "raw.json").write_text(SECRET)
    plan_file.write_text(json.dumps(plan, indent=2) + "\n")
    log.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    with pytest.raises(ValueError, match=reason):
        audit.audit(OUT, [group], check=check)
    assert OUT.exists() == check


def test_never_silently_drop_incomplete_groups(make_group):
    group = make_group()
    with pytest.raises(FileNotFoundError):
        audit.audit(OUT)  # Default requires all ten groups.
    for runs in ([group, group], [Path("runs/other")]):
        with pytest.raises(ValueError, match="Unknown or duplicate"):
            audit.audit(OUT, runs)
    log = group / "observed.jsonl"
    log.write_text("\n".join(log.read_text().splitlines()[1:]))
    with pytest.raises(ValueError, match="Incomplete"):
        audit.audit(OUT, [group])
    assert not OUT.exists()
