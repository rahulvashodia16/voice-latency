"""Ineligible calls can still have real receiver evidence."""

import base64
import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest
import soundfile as sf

from bench import cloud_review, device, trial


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["ready", "closed", "mismatch", "empty"])
async def test_failure_retains_evidence_but_never_earns_review(tmp_path, monkeypatch, kind):
    monkeypatch.setattr(trial, "code_paths", lambda _: [])
    manifest = tmp_path / "input.json"
    source = dict(turns=[dict(file="a.wav")])
    (tmp_path / "a.wav").write_bytes(b"wave")
    manifest.write_text(json.dumps(source))
    args = SimpleNamespace(
        out=tmp_path / "case",
        input=manifest,
        only=None,
        worker=["livekit"],
        resume=False,
        separate=True,
        strategy="assisted",
    )
    args.out.mkdir()
    journal = trial.Journal(args, source)
    label = "livekit-01"
    journal.begin(label)
    pcm = np.array([[0, 300], [71, -213], [1100, 0]], dtype="<i2")
    snapshot = dict(
        frames=len(pcm) + int(kind == "mismatch"),
        pcm=base64.b64encode(pcm).decode(),
        gaps=[[1, 3]],
    )
    if kind == "empty":
        snapshot.update(frames=0, pcm="")
    page = SimpleNamespace(evaluate=AsyncMock(return_value=snapshot))
    if kind == "closed":
        page.evaluate.side_effect = OSError("do not log error text")
    lab = SimpleNamespace(active=SimpleNamespace(events=[dict(event="speech_start")]))
    record = args.out / f"{label}.json"
    with pytest.raises(RuntimeError, match="original") as exc:
        async with device.retain_on_failure(page, lab) as ctx:
            ctx["offsets"].append(99)
            raise RuntimeError("original")
    device.preserve_failed_call(record, exc.value, dict(callbacks=3), "livekit")
    journal.failed(exc.value)
    info = json.loads(record.read_text())
    assert info["incomplete"] and info["offsets"] == [99] and info["events"] == lab.active.events
    assert "do not log" not in record.read_text() and "original" not in record.read_text()
    track = record.with_suffix(".flac")
    if kind == "ready":
        x, sr = sf.read(track, dtype="int16")
        assert sr == device.RATE and np.array_equal(x, pcm)
        assert info["recording_sha256"] == trial.sha(track)
    else:
        assert not track.exists()
        if kind != "empty":
            assert info["capture_failure"] == ("OSError" if kind == "closed" else "ValueError")
    with pytest.raises(ValueError, match="Incomplete attempt"):
        cloud_review.check(record, manifest)
    args.resume = True
    assert trial.Journal(args, source).previous_misses == {label}
    _, entries = trial.load_plan(args.out)
    assert [e["state"] for e in entries] == [
        "planned",
        "started",
        "incomplete_files",
        "failed",
        "resume",
    ]


@pytest.mark.asyncio
async def test_success_no_snapshot_or_download():
    page = SimpleNamespace(evaluate=AsyncMock())
    async with device.retain_on_failure(page, None):
        pass
    page.evaluate.assert_not_awaited()


@pytest.mark.skipif(os.environ.get("MEDIA_TEST") != "1", reason="requires Chromium")
@pytest.mark.asyncio
async def test_browser_failed_recording_uses_exact_worklet_pcm():
    # Execute the actual capture callback and its failure-only export in the browser.
    async with device.async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM_PATH"), args=["--mute-audio"]
        )
        page = await browser.new_page()
        await page.route("http://localhost/**", lambda route: route.fulfill(body="<html></html>"))
        await page.goto("http://localhost/")
        await page.evaluate("""() => {
            window.AudioWorkletNode = class { constructor() { this.port = new EventTarget() } }
        }""")
        await page.evaluate(device.MIC)
        with pytest.raises(ConnectionError) as exc:
            async with device.retain_on_failure(page, SimpleNamespace(active=None)):
                await page.evaluate("""() => {
                    const tap = new AudioWorkletNode(null,'duplex')
                    for(const samples of [[20,-400,800,3001],[-32768,32767]]) {
                        tap.port.dispatchEvent(new MessageEvent('message',
                            {data:{samples:new Int16Array(samples)}}))
                    }
                }""")
                raise ConnectionError("receiver lost")
        ctx = exc.value.incomplete_browser_call
        assert ctx["samples"].tolist() == [[20, -400], [800, 3001], [-32768, 32767]]
        assert ctx["recorder"]["frames"] == 3
        await browser.close()


def test_journal_audit_only_visits_sealed_pairs(tmp_path, monkeypatch):
    monkeypatch.setattr(trial, "code_paths", lambda _: [])
    scenario = dict(turns=[dict(file="a.wav"), dict(file="b.wav")])
    manifest = tmp_path / "input.json"
    manifest.write_text(json.dumps(scenario))
    for row in scenario["turns"]:
        (tmp_path / row["file"]).write_bytes(b"source")
    args = SimpleNamespace(
        out=tmp_path / "calls",
        input=manifest,
        only=None,
        worker=["livekit"],
        resume=False,
        separate=True,
        strategy="assisted",
    )
    args.out.mkdir()
    journal = trial.Journal(args, scenario)
    for i in range(1, 3):
        label = f"livekit-{i:02d}"
        journal.begin(label)
        path = args.out / (label + ".json")
        path.write_bytes(b"record")
        path.with_suffix(".flac").write_bytes(b"pcm")
        if i == 1:
            journal.failed(ConnectionError())
        else:
            journal.saved(path)
    assert list(cloud_review.journal_paths([args.out], manifest)) == [path]
    with pytest.raises(ValueError, match="duplicate"):
        list(cloud_review.journal_paths([args.out, args.out], manifest))
    path.write_bytes(b"other")
    with pytest.raises(ValueError, match="Changed"):
        list(cloud_review.journal_paths([args.out], manifest))
