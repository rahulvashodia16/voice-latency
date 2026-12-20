"""Wire compatibility check, separate from measurements. No grading."""

import argparse
import asyncio
import json
import os
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from bench.challenges import speak
from bench.device import RATE, score
from bench.duplex_voice import AudioInput, LiveProblem, voice
from bench.paired import controller_lock
from bench.trial import durable, sha
from control.admission import RecordedMeter
from workers.cloud import LEDGER


class Quiet:
    def log(self, event, **data):
        pass


def write(path, data):
    with path.open("x") as file:
        durable(file, data)


@asynccontextmanager
async def echo(notes, emit, log):
    codec = AudioInput()

    async def pass_audio(pcm):
        await emit(codec.pcm(pcm))

    yield pass_audio


async def run(out, paid, neutral):
    from bench.duplex_bridge import run_browser

    if paid and not os.environ.get("OPENAI_API_KEY"):
        raise ValueError("Missing service configuration")
    out.mkdir(parents=True, exist_ok=False)
    text = (
        "The hall has five benches with three seats each. How many seats altogether?"
        if neutral == "count"
        else "Where is the extra travel map?"
    )
    notes = (
        ""
        if neutral == "count"
        else "There is a travel map in the supply cupboard. Another is in the upstairs lobby."
    )
    clip = resample_poly(speak(text, "Karen"), RATE, 16000).astype(np.float32)
    scenario = dict(notes=notes, turns=[dict(text=text, end_ms=1000 * len(clip) / RATE)])
    sf.write(out / "mic.flac", clip, RATE, subtype="PCM_16")
    write(
        out / "request.json",
        dict(offer=scenario, mode="service" if paid else "echo", microphone=sha(out / "mic.flac")),
    )
    record = []
    with controller_lock(LEDGER.parent) if paid else nullcontext():
        meter = RecordedMeter(LEDGER, Quiet()) if paid else None

        @asynccontextmanager
        async def service(notes, emit, log):
            try:
                async with voice(meter, record, notes, emit, log) as sender:
                    yield sender
            except Exception as error:
                record.append(
                    dict(
                        kind="compatibility_fault",
                        name=str(error) if isinstance(error, LiveProblem) else type(error).__name__,
                        status=getattr(error, "status", None),
                    )
                )
                raise

        try:
            data, events, offsets, network = await run_browser(
                service if paid else echo, scenario, [clip], call_limit=48
            )
            sf.write(out / "recording.flac", data, RATE, subtype="PCM_16")
            score(data, RATE, scenario["turns"], [clip], offsets, network["gaps"])
            (turn,) = scenario["turns"]
            write(
                out / "capture.json",
                dict(
                    events=events,
                    offsets=offsets,
                    network=network,
                    turns=scenario["turns"],
                    sha=sha(out / "recording.flac"),
                ),
            )
            print(
                "aligned",
                turn["aligned"],
                "gaps",
                len(network["gaps"]),
                "heard",
                turn["first"] is not None,
            )
            if not paid:
                good = (
                    turn["aligned"]
                    and not network["gaps"]
                    and turn["first"] is not None
                    and np.max(np.abs(data[:, 1].astype(np.int32))) > 250
                )
                if not good:
                    raise RuntimeError("Local echo test failed")
        except BaseException as error:
            part = getattr(error, "incomplete_browser_call", {})
            if "samples" in part:
                sf.write(out / "interrupted.flac", part["samples"], RATE, subtype="PCM_16")
            write(
                out / "failure.json",
                dict(
                    kind=type(error).__name__,
                    events=part.get("events", []),
                    bridge=part.get("bridge", {}),
                ),
            )
            raise
        finally:
            if meter:
                cost = meter.ledger()
                meter.close()
                print("cost", json.dumps(cost))
            else:
                cost = {}
            write(out / "voice.json", dict(events=record, local_estimate=cost))
    if paid and not any(e["kind"] == "settlement" for e in record):
        raise RuntimeError("No complete usage")


if __name__ == "__main__":
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    cli.add_argument("--paid", action="store_true")
    cli.add_argument("--neutral", choices=("count", "map"), default="map")
    asyncio.run(run(**vars(cli.parse_args())))
