"""Counterbalanced browser echo with the original human waveform. No APIs."""

import argparse
import asyncio
import os
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf

from bench import device
from bench.duplex_smoke import echo, write
from bench.mic_delivery_audit import compare as inspect_runs
from bench.mic_integrity import RATE, SCHEDULE, compare, inputs
from bench.trial import durable, sha

PANEL = Path("bench/callers/requests/input.json")


def quantize(x):
    return np.floor(np.asarray(x, dtype="f8") * 32768 + 0.5).clip(-32768, 32767).astype("i2")


async def collect(root, before, after):
    from bench.duplex_bridge import run_browser

    settings = inputs(before, after)
    root.mkdir(parents=True, exist_ok=False)
    scenario, clips = device.read_inputs(PANEL, RATE)
    turns = scenario["turns"][: len(SCHEDULE)]
    for name, code in settings.items():
        (root / (name + ".js")).write_text(code)
    paths = [
        PANEL,
        *(PANEL.parent / t["file"] for t in turns),
        Path(__file__).relative_to(Path.cwd()),
        Path("bench/device.py"),
        Path("bench/mic_delivery_audit.py"),
        Path("bench/mic_integrity.py"),
        Path("client/dist/duplex.js"),
        Path("bench/duplex_bridge.py"),
        Path("results/engineering/development/microphone/PROTOCOL.md"),
    ]
    write(
        root / "plan.json",
        dict(
            order=SCHEDULE,
            files={str(p): sha(p) for p in paths},
            programs={p.name: sha(p) for p in sorted(root.glob("*.js"))},
        ),
    )
    print("prepared", sha(root / "plan.json"), flush=True)
    with (root / "trials.jsonl").open("x") as f:
        for m, label in enumerate(SCHEDULE):
            pos = m // 2 * 2
            segment = clips[pos : pos + 2]
            call = dict(turns=[dict(t) for t in turns[pos : pos + 2]])
            receipt = dict(n=m + 1, condition=label, indices=[pos + 1, pos + 2])
            path = root / f"record-{m + 1}.flac"
            try:
                with patch.object(device, "MIC", settings[label]):
                    data, events, offsets, stats = await run_browser(echo, call, segment, call_limit=50)
                sf.write(path, data, RATE, subtype="PCM_16")
                receipt.update(sha=sha(path), network=stats, offsets=offsets)
                device.score(data, RATE, call["turns"], segment, offsets, stats["gaps"])
                rows = []
                for _i, (signal, guess, turn) in enumerate(
                    zip(segment, offsets, call["turns"], strict=True)
                ):
                    ref = quantize(signal)
                    r = compare(data[:, 0], ref, guess)
                    a = max(0, guess - RATE // 5)
                    b = min(len(data), guess + len(ref) + RATE // 2)
                    runs = inspect_runs(ref, data[a:b, 0], turn["start"] - a)
                    rows.append(
                        dict(
                            **r,
                            aligned=turn["aligned"],
                            checked=runs,
                            reference_start=turn["start"],
                            tail_end=turn["end"],
                        )
                    )
                receipt.update(results=rows)
                print(m + 1, label, [e["wrong"] for e in rows], stats["gaps"][:4], flush=True)
            except Exception as error:
                part = getattr(error, "incomplete_browser_call", None) or {}
                if "samples" in part:
                    sf.write(path, part["samples"], RATE, subtype="PCM_16")
                    receipt["partial"] = sha(path)
                receipt["error"] = type(error).__name__
                print(m + 1, label, receipt["error"], flush=True)
            durable(f, receipt)
    print("observed", sha(root / "trials.jsonl"))


if __name__ == "__main__":
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    for field in ("root", "before", "after"):
        cli.add_argument(field, type=Path)
    asyncio.run(collect(**vars(cli.parse_args())))
