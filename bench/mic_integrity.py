"""Neutral no-provider browser test of virtual microphone continuity."""

import argparse
import asyncio
import os
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf
from scipy.signal import correlate

from bench import device
from bench.duplex_smoke import echo, write
from bench.trial import durable, sha

SCHEDULE = ("before", "after", "after", "before", "after", "before", "before", "after")
RATE = 48000
SEED = 719238


def probes():
    rng = np.random.default_rng(SEED)
    return [
        rng.choice([-1, 1], n).astype("i2") * rng.integers(1280, 6433, n, dtype="i2")
        for n in (63437, 85309)
    ]


def compare(signal, source, guess):
    """Per-sample direct comparison, including all leading and trailing samples."""
    left = max(0, guess - RATE // 5)
    region = signal[left : guess + len(source) + RATE // 2].astype("f8")
    if len(region) < len(source):
        raise ValueError("Short capture")
    pos = int(np.argmax(correlate(region, source.astype("f8"), "valid")))
    y = region[pos : pos + len(source)]
    err = np.abs(y - source)
    mask = err > 1
    indices = np.flatnonzero(mask)
    spans = [
        (int(g[0]), int(g[-1] + 1))
        for g in np.split(indices, np.flatnonzero(np.diff(indices) > 1) + 1)
        if len(g)
    ]
    return dict(
        guess=guess,
        start=left + pos,
        correlation=float(np.corrcoef(y, source)[0, 1]) if np.std(y) else 0.0,
        wrong=int(mask.sum()),
        quiet=int((abs(y) < 4).sum()),
        segments=len(spans),
        first=spans[:10],
        last=spans[-1:],
    )


def inputs(before, after):
    source = before.read_text().rstrip()
    target = after.read_text().rstrip()
    if device.MIC not in (source, target) or target == source or not target.startswith("() =>"):
        raise ValueError("Missing pinned mic")
    return {"before": source, "after": target}


async def collect(root, before, after):
    from bench.duplex_bridge import run_browser

    settings = inputs(before, after)
    root.mkdir(parents=True, exist_ok=False)
    raw = probes()
    clips = [x.astype("f4") / 32768 for x in raw]
    for i, x in enumerate(raw):
        sf.write(root / f"probe{i}.flac", x, RATE, subtype="PCM_16")
    for name, code in settings.items():
        (root / (name + ".js")).write_text(code)
    write(
        root / "plan.json",
        dict(
            order=SCHEDULE,
            seed=SEED,
            files={p.name: sha(p) for p in sorted(root.glob("*"))},
            driver=sha(Path(__file__)),
            recorder=sha(Path("client/dist/duplex.js")),
            bridge=sha(Path("bench/duplex_bridge.py")),
        ),
    )
    print("prepared", sha(root / "plan.json"), flush=True)
    with (root / "trials.jsonl").open("x") as f:
        for n, label in enumerate(SCHEDULE, 1):
            receipt = dict(n=n, condition=label)
            scenario = dict(turns=[dict(text="", end_ms=len(x) * 1000 / RATE) for x in raw])
            path = root / f"record-{n}.flac"
            try:
                with patch.object(device, "MIC", settings[label]):
                    data, events, offsets, stats = await run_browser(
                        echo, scenario, clips, call_limit=30
                    )
                sf.write(path, data, RATE, subtype="PCM_16")
                receipt.update(sha=sha(path), network=stats, offsets=offsets)
                result = [
                    compare(data[:, 0], source, guess)
                    for source, guess in zip(raw, offsets, strict=True)
                ]
                receipt.update(results=result)
                print(n, label, [e["wrong"] for e in result], stats["gaps"][:4], flush=True)
            except Exception as error:
                part = getattr(error, "incomplete_browser_call", None) or {}
                if "samples" in part:
                    sf.write(path, part["samples"], RATE, subtype="PCM_16")
                    receipt["partial"] = sha(path)
                receipt["error"] = type(error).__name__
                print(n, label, receipt["error"], flush=True)
            durable(f, receipt)
    print("observed", sha(root / "trials.jsonl"))


if __name__ == "__main__":
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    for field in ("root", "before", "after"):
        cli.add_argument(field, type=Path)
    asyncio.run(collect(**vars(cli.parse_args())))
