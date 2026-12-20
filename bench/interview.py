"""Run a local, continuous voice call through the built microphone UI.

Only this driver sees the caller files. The worker receives audio over WebRTC,
call notes, and any live setting changes made through the normal browser UI.
"""

import argparse
import asyncio
import hashlib
import json
import subprocess
import tempfile
from copy import deepcopy
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from bench import device
from bench.scoring import speech_regions
from control.rooms import ROOT, Lab

RATE = 48000


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def freeze(directory, scenario):
    """Freeze inputs, implementation and model identifiers before opening a room."""
    directory.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        for i, turn in enumerate(scenario["turns"], 1):
            raw = Path(tmp) / f"{i}.aiff"
            subprocess.run(["say", "-v", scenario["voice"], "-o", raw, turn["question"]], check=True)
            x, rate = sf.read(raw, dtype="float32")
            y = resample_poly(x, RATE, rate)
            y = np.pad(0.8 * y / np.max(np.abs(y)), (RATE // 5, RATE // 5))
            regions = speech_regions(y, RATE)
            end = regions[-1][1]
            path = directory / f"caller-{i:02}.flac"
            sf.write(path, y[: end + RATE // 6], RATE, subtype="PCM_16")
            turn.update(file=path.name, end_ms=end / 48, sha256=digest(path))
    write(directory / "call.json", scenario)
    files = [
        *ROOT.glob("workers/**/*.py"),
        *ROOT.glob("control/*.py"),
        *ROOT.glob("client/src/*.ts"),
        *ROOT.glob("client/public/*.js"),
        ROOT / "bench/device.py",
        ROOT / "bench/interview.py",
        ROOT / "bench/scoring.py",
        ROOT / "bench/adapter/conversations.gguf",
    ]
    hashes = {
        str(p.relative_to(ROOT)): digest(p)
        for p in sorted(files)
        if ".venv" not in p.parts and "__pycache__" not in p.parts
    }
    write(directory / "freeze.json", dict(inputs=digest(directory / "call.json"), files=hashes))


def verify(directory, *, replay=False):
    manifest = json.loads((directory / "freeze.json").read_text())
    if digest(directory / "call.json") != manifest["inputs"]:
        raise ValueError("The frozen caller manifest changed.")
    scenario, clips = device.read_inputs(directory / "call.json", RATE)
    for turn in scenario["turns"]:
        if digest(directory / turn["file"]) != turn["sha256"]:
            raise ValueError("The frozen waveform changed.")
    actual = {name: digest(ROOT / name) for name in manifest["files"]}
    changed = [name for name, value in actual.items() if manifest["files"][name] != value]
    if changed and not replay:
        raise ValueError(
            f"The frozen implementation changed in {changed}. Use --replay for a new build."
        )
    return scenario, clips, dict(inputs=manifest["inputs"], files=actual, changed=changed, replay=replay)


async def before_turn(page, turn):
    if not (level := turn.get("switch")):
        return
    async with page.expect_response(lambda r: r.url.endswith("/api/pause")) as sent:
        await page.locator(f'#live-pause [data-level="{level}"]').click(timeout=3500)
    response = await sent.value
    if not response.ok:
        raise RuntimeError(await response.text())
    ack = await response.json()
    if ack["level"] != level:
        raise ValueError("Unexpected acknowledgement")
    await page.wait_for_selector(f'#live-pause [data-level="{level}"][aria-pressed=true]', timeout=3000)
    turn["confirmed"] = ack
    print("Applied in this room", ack, flush=True)


async def run(directory, out, *, replay=False):
    scenario, clips, receipt = verify(directory, replay=replay)
    out.mkdir(parents=True, exist_ok=False)
    write(out / "source.json", receipt)
    for worker in scenario["order"]:
        case = deepcopy(scenario)
        async with Lab(local=True, interactive=True) as lab:
            lab.reference = case.get("reference_mode", False)
            pcm, events, offsets, stats = await device.browser_call(
                lab, worker, case["setting"], case, clips, tuned=case["tuned"], before_turn=before_turn
            )
        path = out / f"{worker}.flac"
        sf.write(path, pcm, RATE, subtype="PCM_16")
        turns = case["turns"]
        device.score(pcm, RATE, turns, clips, offsets, stats["gaps"])
        public = [
            {k: e[k] for k in ("ns", "event", "level", "pause_ms", "text", "interrupted") if k in e}
            for e in events
            if e["event"] in {"pause_applied", "final", "answer", "speech_start", "ready", "done"}
        ]
        for i, t in enumerate(turns):
            stop = turns[i + 1]["ns"] if i + 1 < len(turns) else float("inf")
            rows = [e for e in public if t["ns"] <= e["ns"] < stop]
            t["heard"] = [e["text"] for e in rows if e["event"] == "final"]
            t["answers"] = [
                e["text"] for e in rows if e["event"] == "answer" and not e.get("interrupted")
            ]
            print(worker, i + 1, t["ms"], t["aligned"], t["answers"], flush=True)
        write(
            out / f"{worker}.json",
            dict(
                worker=worker,
                recording=path.name,
                sha256=digest(path),
                turns=turns,
                events=public,
                offsets=offsets,
                gaps=stats["gaps"],
                chromium=stats["chromium"],
            ),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("--prepare", type=Path, help="New JSON scenario for macOS speech synthesis")
    parser.add_argument("--run", type=Path, help="Empty destination for a new pair of calls")
    parser.add_argument(
        "--replay",
        action="store_true",
        help="Retain input checks but record changed source in a separate run",
    )
    args = parser.parse_args()
    if args.replay and (args.prepare or not args.run):
        parser.error("--replay requires existing inputs and a new --run directory")
    if args.prepare:
        freeze(args.inputs, json.loads(args.prepare.read_text()))
    if args.run:
        asyncio.run(run(args.inputs, args.run, replay=args.replay))
