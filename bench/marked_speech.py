"""Create short, synthetic phrases once for an offline LiveKit delivery test.

Read-only verification uses only the standard library and no credentials.
The optional paid step uses the exact experimental voice and admission ledger.
"""

import argparse
import asyncio
import hashlib
import json
import wave
from contextlib import closing
from pathlib import Path

CASES = (
    ("plain", ["The hall opens at noon."]),
    ("emphasis", ["The title is *Walking Among Trees*."]),
    ("strong", ["The second route is **closed**."]),
    ("code", ["Type `update` to refresh the list."]),
    ("symbol", ["It is sunny. ☀️"]),
    ("identifier", ["The name is room_north."]),
    ("two_phrases", ["Use the *upper* gate.", "The lower one is locked."]),
    ("two_unmarked", ["Doors open at six.", "Arrive early."]),
    ("arithmetic", ["Four times three is twelve."]),
    ("list", ["1. Choose a date."]),
)


def plan():
    return [
        dict(case=name, part=part, text=phrase)
        for name, phrases in CASES
        for part, phrase in enumerate(phrases, 1)
    ]


def path_for(row):
    return f"{row['case']}-{row['part']}.wav"


def recordings(folder):
    rows = [json.loads(line) for line in (folder / "offers.jsonl").read_text().splitlines()]
    offers = plan()
    if len(rows) != len(offers) * 2:
        raise ValueError("Incomplete test recording set")
    group = {}
    for step, planned in enumerate(offers):
        begin, row = rows[2 * step : 2 * step + 2]
        if (
            begin != dict(**planned, state="begin")
            or row["state"] != "recorded"
            or any(row[key] != value for key, value in planned.items())
        ):
            raise ValueError("Different phrase recorded")
        path = folder / path_for(planned)
        if (
            row["recording"] != path.name
            or hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]
        ):
            raise ValueError("Recording identity mismatch")
        with wave.open(str(path)) as audio:
            if (
                audio.getnchannels(),
                audio.getframerate(),
                audio.getsampwidth(),
                audio.getcomptype(),
            ) != (1, 24000, 2, "NONE"):
                raise ValueError("Unexpected recording format")
            pcm = audio.readframes(audio.getnframes())
            if not pcm or len(pcm) != 2 * audio.getnframes():
                raise ValueError("Bad frame count")
        group.setdefault(planned["case"], []).append(pcm)
    return group


async def run(folder, paid):
    offers = plan()
    print(len(offers), "new syntheses", sum(len(r["text"]) + 2 for r in offers) * 180, "reserved micros")
    if not paid:
        return
    import aiohttp

    from bench.flash_mode import measure
    from bench.trial import durable, sha
    from bench.voice_values import Trace
    from control.admission import RecordedMeter
    from workers.cloud import LEDGER
    from workers.voice_output import Flash

    folder.mkdir(parents=True, exist_ok=False)
    files = [
        Path(__file__),
        Path("bench/flash_mode.py"),
        Path("workers/voice_output.py"),
        Path("workers/voice_streams.py"),
    ]
    data = dict(
        offers=offers,
        hashes={str(p): sha(p) for p in files},
        model=Flash.model,
        voice=Flash.voice,
        rate=24000,
    )
    (folder / "plan.json").write_text(json.dumps(data, indent=2) + "\n")
    trace = Trace()
    with (folder / "offers.jsonl").open("x") as out, closing(RecordedMeter(LEDGER, trace)) as meter:
        async with aiohttp.ClientSession() as client:
            voice = Flash(client, trace, meter)
            voice.channel.admission = meter.admission
            try:
                for row in offers:
                    durable(out, dict(**row, state="begin"))
                    try:
                        info = await measure(voice, row["text"], folder / path_for(row))
                    except Exception as exc:
                        durable(out, dict(**row, state="failed", error=type(exc).__name__))
                        raise RuntimeError("Synthesis interrupted. Inspect the local journal.") from None
                    durable(out, dict(**row, state="recorded", **info))
                    print(path_for(row), info["ready_ms"], info["duration_ms"], flush=True)
            finally:
                await voice.close()
    recordings(folder)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--paid", action="store_true")
    asyncio.run(run(**vars(cli.parse_args())))
