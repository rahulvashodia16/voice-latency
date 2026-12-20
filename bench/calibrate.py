"""Exercise the browser audio path against known gaps before spending money."""

import argparse
import asyncio
import json
from pathlib import Path

import numpy as np
import soundfile as sf

from bench.browser import Browser
from bench.fixtures import FIXTURES
from bench.scoring import on_time, render_ms, speech_regions


async def calibrate(out=None):
    if out is None:
        out = Path("runs/calibration")
        out.mkdir(exist_ok=True, parents=True)
    else:
        out.mkdir(exist_ok=False, parents=True)
    fixture = json.loads((FIXTURES / "index.json").read_text())["dev-short-01"]
    results = []
    async with Browser() as b:
        for gap in [-100, 100, 450, 499, 500, 501, 750]:
            meta, pcm = await b.capture(None, "dev-short-01", fixture["end"], gap=gap)
            assert not meta.get("gaps"), "unstable browser audio clock"
            clean, sr = sf.read(FIXTURES / "dev-short-01.wav", dtype="int16")
            pos = meta["offset"]
            stop = fixture["end"]
            assert np.max(np.abs(pcm[pos : pos + stop, 0].astype(int) - clean[:stop])) <= 1
            frame = speech_regions(pcm[:, 1], sr)[0][0]
            measured = (frame - meta["inputEnd"]) * 1000 / sr
            assert abs(measured - gap) <= 10 and on_time(measured, True) == (0 <= gap < 500)
            results.append(
                {
                    "scheduled_ms": gap,
                    "measured_ms": measured,
                    "render_ms": render_ms(meta, frame),
                    "strict_pass": on_time(measured, True),
                    "browser": b.browser.version,
                }
            )
            sf.write(out / f"{gap}.wav", pcm, 48000)
            print(results[-1], flush=True)
    (out / "results.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, help="Save a new check without replacing earlier evidence")
    asyncio.run(calibrate(cli.parse_args().out))
