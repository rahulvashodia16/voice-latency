"""Compare *recognition* on paced public or synthetic audio. Never scores playout.

Each file gets a fresh connection for each decoder. The end mark and words
remain with the evaluator. Neither controls the sender or the recognizers.
"""

import argparse
import asyncio
import base64
import hashlib
import json
import math
import os
import time
from contextlib import AsyncExitStack
from pathlib import Path

import aiohttp
import numpy as np

from bench.device import read_inputs
from bench.transcription import edits, words
from control.budget import CloudMeter
from control.rooms import ROOT, child_env, terminate
from workers.cloud import CLOUD_STT, LEDGER
from workers.common import STT_MODEL, STT_URL
from workers.turn_policy import identity

GLOBAL = "wss://api.deepgram.com/v2/listen"
SYSTEMS = {
    "regional": (STT_URL, CLOUD_STT, 40, {}),
    "regional-en": (STT_URL, STT_MODEL, 0, {}),
    "regional-hint": (STT_URL, CLOUD_STT, 40, {"language_hint": "en"}),
    "global-en": (GLOBAL, STT_MODEL + "-v1.5", 0, {}),
    "global-multi": (GLOBAL, CLOUD_STT + "-v1.5", 40, {"language_hint": "en"}),
}
LOCAL = "local"
SCRIBE = {
    "scribe-3": {
        "model_id": "scribe_v3_live",
        "commit_strategy": "turn_prediction",
        "end_of_turn_threshold": 0.8,
        "eager_end_of_turn_threshold": 0.3,
        "vad_silence_threshold_secs": 1.5,
    },
    "scribe-2": {
        "model_id": "scribe_v2_realtime",
        "commit_strategy": "vad",
        "vad_silence_threshold_secs": 0.3,
    },
}
SCRIBE_EVENTS = {
    "partial_transcript": "Update",
    "eager_end_of_turn": "EagerEndOfTurn",
    "turn_resumed": "TurnResumed",
    "committed_transcript": "EndOfTurn",
}


async def open_scribe(stack, client, meter, name, row, duration):
    """Real-time microphone input only. No manual commit on annotated boundaries."""
    meter.reserve("elevenlabs", math.ceil((duration + 5) / 60) * 10_000, "scribe recognition screen")
    before = time.monotonic()
    ws = await stack.enter_async_context(
        client.ws_connect(
            "wss://api.elevenlabs.io/v1/speech-to-text/realtime",
            params=dict(audio_format="pcm_16000", language_code="en", **SCRIBE[name]),
            headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"]},
        )
    )
    info = await ws.receive_json()
    if info.get("message_type") != "session_started":
        raise RuntimeError("No Scribe handshake")
    row.update(
        connect_ms=round((time.monotonic() - before) * 1000, 2),
        models=SCRIBE[name]["model_id"],
        offset_ms=0,
    )
    pending = bytearray()

    async def send(block):
        pending.extend(block)
        if len(pending) >= 3200:
            await ws.send_json(
                dict(
                    message_type="input_audio_chunk",
                    audio_base_64=base64.b64encode(pending).decode("ascii"),
                    sample_rate=16000,
                    commit=False,
                )
            )
            pending.clear()

    async def receive():
        async for frame in ws:
            event = frame.json()
            kind = event.get("message_type")
            if kind in SCRIBE_EVENTS:
                yield {
                    "event": SCRIBE_EVENTS[kind],
                    "transcript": event.get("text"),
                    "end_of_turn_confidence": event.get("turn_probability"),
                }
            elif kind != "committed_transcript_with_timestamps":
                raise RuntimeError("Scribe declined the stream")

    return send, receive


def compare(row, text, end_ms):
    ref = words(text)
    events = row["events"]
    ends = [e for e in events if e["event"] == "EndOfTurn" and e["text"]]
    transcript = " ".join(e["text"] for e in ends)
    target = identity(transcript)
    seen = [e for e in events if identity(e["text"]) == target and target]

    def elapsed(e):
        return round(e["time_ms"] - end_ms, 2)

    return dict(
        transcript=transcript,
        terms=len(ref),
        edits=edits(ref, words(transcript)),
        ends=len(ends),
        early_ends=sum(e["time_ms"] < end_ms for e in ends),
        final_ms=elapsed(ends[-1]) if ends else None,
        first_exact_final_ms=elapsed(seen[0]) if seen else None,
    )


async def open_stream(stack, client, meter, name, row, duration):
    if name in SCRIBE:
        return await open_scribe(stack, client, meter, name, row, duration)
    if name == LOCAL:
        proc = await asyncio.create_subprocess_exec(
            ROOT / "workers/pipecat/.venv/bin/python",
            "-m",
            "workers.recognize",
            "preview",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            env=child_env(),
        )
        stack.push_async_callback(terminate, proc)
        if await proc.stdout.readline() != b"ready\n":
            raise RuntimeError("Local recognition failed to start")

        async def send(block):
            proc.stdin.write(block)
            await proc.stdin.drain()

        async def receive():
            while line := await proc.stdout.readline():
                name, s = json.loads(line)
                tag = dict(
                    start="StartOfTurn",
                    partial="Update",
                    draft="EagerEndOfTurn",
                    resume="TurnResumed",
                    end="EndOfTurn",
                ).get(name)
                if tag:
                    yield {"event": tag, "transcript": s}

        return send, receive
    url, model, pre, extra = SYSTEMS[name]
    meter.reserve("deepgram", math.ceil((duration + 3) * 20_000 / 60), "flux recognition screen")
    params = dict(
        model=model,
        encoding="linear16",
        sample_rate=16000,
        eot_threshold=0.8,
        eot_timeout_ms=1500,
        eager_eot_threshold=0.3,
        **extra,
    )
    before = time.monotonic()
    ws = await stack.enter_async_context(
        client.ws_connect(
            url, params=params, headers={"Authorization": "Token " + os.environ["DEEPGRAM_API_KEY"]}
        )
    )
    info = await ws.receive_json()
    if info.get("type") != "Connected":
        raise RuntimeError("No recognition handshake")
    row.update(
        connect_ms=round((time.monotonic() - before) * 1000, 2),
        models=info.get("model_info") or info.get("models"),
        offset_ms=pre,
    )
    if pre:
        await ws.send_bytes(bytes(pre * 32))

    async def receive():
        async for frame in ws:
            event = frame.json()
            if event.get("type") == "Error":
                raise RuntimeError("Provider error")
            if event.get("event"):
                yield event

    return ws.send_bytes, receive


async def capture(signal, systems, client, meter):
    rows = {name: dict(events=[]) for name in systems}
    payload = np.rint(np.clip(signal, -1, 1) * 32767).astype("<i2").tobytes()
    # Fixed leading silence and enough time for ordinary end-of-turn timeout.
    lead = 0.4
    payload = bytes(round(lead * 32000)) + payload + bytes(32000 * 2)
    packet = 3200 if SCRIBE.keys() & set(systems) else 640
    payload += bytes(-len(payload) % packet)
    duration = len(payload) / 32000

    async with AsyncExitStack() as stack:

        async def connect(name):
            try:
                async with asyncio.timeout(8):
                    return await open_stream(stack, client, meter, name, rows[name], duration)
            except (OSError, aiohttp.ClientError, RuntimeError, TimeoutError) as e:
                rows[name].update(error=type(e).__name__, status=getattr(e, "status", None))
                if "spending limit" in str(e):
                    raise

        opened = await asyncio.gather(*(connect(n) for n in systems))
        start = time.monotonic()

        async def drive(row, send, receive):
            async def read():
                async for evt in receive():
                    row["events"].append(
                        dict(
                            time_ms=round((time.monotonic() - start - lead) * 1000, 2),
                            event=evt["event"],
                            text=(evt.get("transcript") or "").strip(),
                            confidence=evt.get("end_of_turn_confidence"),
                            window=evt.get("audio_window_end"),
                            words=evt.get("words", []),
                        )
                    )
                raise RuntimeError("Recognizer disconnected")

            reader = asyncio.create_task(read())
            slip = 0
            try:
                async with asyncio.timeout(duration + 1.5):
                    for i in range(0, len(payload), 640):
                        target = start + (i + 640) / 32000
                        await asyncio.sleep(max(0, target - time.monotonic()))
                        if reader.done():
                            reader.result()
                        slip = max(slip, time.monotonic() - target)
                        await send(payload[i : i + 640])
                    await asyncio.sleep(0.25)
                    if reader.done():
                        reader.result()
            except (TimeoutError, aiohttp.ClientError, OSError, ValueError, RuntimeError) as e:
                row["error"] = type(e).__name__
            finally:
                row["max_schedule_slip_ms"] = round(slip * 1000, 2)
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)

        await asyncio.gather(*(drive(rows[n], *p) for n, p in zip(systems, opened, strict=True) if p))
    return rows


async def run(args):
    scenario, clips = read_inputs(args.input, 16000)
    if not 1 <= args.start <= (args.stop or len(clips)) <= len(clips):
        raise ValueError("Invalid index range")
    if set(args.systems) - {LOCAL} and not args.paid:
        raise ValueError("Cloud recognition screen requires --paid")
    meter = CloudMeter(LEDGER)
    try:
        async with aiohttp.ClientSession() as session:
            with args.output.open("x") as f:
                for i in range(args.start - 1, args.stop or len(clips)):
                    turn = scenario["turns"][i]
                    rows = await capture(clips[i], list(dict.fromkeys(args.systems)), session, meter)
                    for name, row in rows.items():
                        stats = compare(row, turn["text"], turn["end_ms"])
                        print(
                            i + 1,
                            name,
                            stats["edits"],
                            stats["ends"],
                            stats["first_exact_final_ms"],
                            stats["final_ms"],
                            row.get("error", "ok"),
                            row.get("status", ""),
                            flush=True,
                        )
                        f.write(
                            json.dumps(
                                dict(
                                    source=turn["file"],
                                    index=i + 1,
                                    sha256=hashlib.sha256(
                                        (args.input.parent / turn["file"]).read_bytes()
                                    ).hexdigest(),
                                    system=name,
                                    **row,
                                    **stats,
                                ),
                                ensure_ascii=False,
                            )
                            + "\n"
                        )
                    f.flush()
                    if any(row.get("status") in {400, 401, 402, 403, 429} for row in rows.values()):
                        raise RuntimeError("Provider declined the comparison")
    finally:
        meter.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--systems", required=True, nargs="+", choices=[*SYSTEMS, *SCRIBE, LOCAL])
    cli.add_argument("--start", type=int, default=1)
    cli.add_argument("--stop", type=int)
    cli.add_argument("--paid", action="store_true")
    asyncio.run(run(cli.parse_args()))
