"""Silent AI-to-AI SIP calls. Only received telephone audio reaches the AI caller."""

import argparse
import asyncio
import audioop
import base64
import hashlib
import json
import os
import secrets
from datetime import datetime, timezone
from functools import partial

import aiohttp
import numpy as np
import soundfile as sf

from bench.run import OUT, digest, save_json
from bench.scoring import speech_regions
from bench.sip import Bridge, database
from control.rooms import Lab
from workers.common import RT_SECONDS

RATE = 8000
CALLER_MODEL = "gpt-realtime"
GOAL = """You are a patient, calling a fictional clinic to plan your own visit. I am the receptionist.
Your goal is to find a free appointment for yourself and see how it fits my office hours.
Ask one short English question, at most seven words. Stay in character as the patient.
No greetings, filler, personal details, actual bookings or invented facts. """
OPEN = "Start by asking me when I can fit you in."
FOLLOW = "Use a specific detail you heard in my last answer to ask a new, relevant follow-up."
VISITOR = """You are a caller seeking practical advice about an everyday hobby.
Ask one natural, short spoken question in English. No greeting or role labels.
Never speak for the other person. Avoid real personal data or requests for live information. """
BEGIN = "Choose the hobby and a specific problem yourself. Ask for help."


async def event(ws):
    msg = await ws.receive_json()
    if msg["type"] == "error":
        raise RuntimeError("Caller rejected request " + str(msg["error"].get("code")))
    return msg


async def setup(ws, goal=GOAL):
    codec = {"type": "audio/pcmu"}
    await ws.send_json(
        dict(
            type="session.update",
            session=dict(
                type="realtime",
                instructions=goal,
                output_modalities=["audio"],
                max_output_tokens=512 if goal == VISITOR else 128,
                audio=dict(
                    input=dict(format=codec, turn_detection=None),
                    output=dict(format=codec, voice="coral"),
                ),
            ),
        )
    )
    while True:
        msg = await event(ws)
        if msg["type"] == "session.updated":
            session = msg["session"]
            audio = session["audio"]
            if audio["input"].get("turn_detection") is not None or any(
                audio[side]["format"]["type"] != "audio/pcmu" for side in ("input", "output")
            ):
                raise ValueError("Caller must use manual turns and PCMU")
            return dict(model=session["model"], voice=audio["output"]["voice"], codec="PCMU")


def wire(pcm):
    return audioop.lin2ulaw(pcm.tobytes(), 2)


async def ask(ws, heard, final=False, *, goal=GOAL, opening=OPEN):
    if heard:
        await ws.send_json(
            dict(type="input_audio_buffer.append", audio=base64.b64encode(heard).decode())
        )
        await ws.send_json(dict(type="input_audio_buffer.commit"))
    instructions = goal + (FOLLOW if heard else opening)
    await ws.send_json(dict(type="response.create", response={"instructions": instructions}))
    audio = bytearray()
    text = ""
    while True:
        msg = await event(ws)
        if msg["type"] == "response.output_audio.delta":
            audio.extend(base64.b64decode(msg["delta"], validate=True))
            if len(audio) > (16 if goal == VISITOR else 6) * RATE:
                raise ValueError("Caller audio exceeded its limit")
        elif msg["type"] == "response.output_audio_transcript.done":
            text = msg["transcript"]
        elif msg["type"] == "response.done":
            reply = msg["response"]
            if reply["status"] != "completed" or not audio or not text:
                reason = (reply.get("status_details") or {}).get("reason", "unknown")
                raise RuntimeError(f"Incomplete caller audio ({reply['status']}, {reason}, {len(audio)} bytes)")
            samples = np.frombuffer(audioop.ulaw2lin(audio, 2), "<i2")
            if final:
                await ws.close()
            return samples, text, reply.get("usage")


async def converse(call, ws, turns, pcm, deadline, *, request=ask, session=None, reply_limit=None):
    pending = asyncio.create_task(request(ws, None))
    end = None

    def advance(now, last):
        nonlocal pending, end
        if session is not None:
            session["heartbeat"] = asyncio.get_running_loop().time()
        if pending is not None:
            if not pending.done():
                return False
            samples, question, usage = pending.result()
            if len(turns) == 2 and deadline is not None:
                # The caller socket has closed. Let the receptionist finish on the SIP connection.
                deadline.reschedule(None)
            pending = None
            start = max(RATE, now + 960)
            if start + len(samples) >= len(pcm):
                return True
            pcm[start : start + len(samples), 0] = samples
            regions = speech_regions(pcm[start - 800 : start + len(samples), 0], RATE)
            if not regions:
                raise ValueError("Silent caller")
            end = start - 800 + regions[-1][1]
            turns.append(dict(question=question, caller_usage=usage, start_frame=start, end_frame=end))
        # Wait for the agent's returned speech to end before giving it to the caller.
        if reply_limit is not None and now - end > RATE * reply_limit and last <= end:
            raise TimeoutError("No receiver speech within the visitor's response window")
        if last <= end or now - last < (10000 if session is not None else 5600):
            return False
        turn = turns[-1]
        # Start before the question, so talking over the caller cannot appear as a quick reply.
        left = max(0, turn["start_frame"] - 800)
        right = min(now, last + 1600)
        region = pcm[left:right, 1]
        speech = speech_regions(region, RATE)
        if not speech:
            return False
        onset = left + speech[0][0]
        turn.update(
            first_frame=onset, first_audio_ms=(onset - end) / 8, reply_end_frame=left + speech[-1][1]
        )
        if len(turns) == 3:
            return True
        left = max(0, min(end, onset) - 800)
        heard = wire(pcm[left:right, 1])
        turn.update(sent_frames=[left, right], sent_pcmu_sha256=hashlib.sha256(heard).hexdigest())
        pending = asyncio.create_task(request(ws, heard, final=len(turns) == 2))
        return False

    try:
        return await call.stream(pcm, advance)
    finally:
        if pending is not None:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)


def check(pcm, record):
    net = record["network"]
    if not (net["auth"] and net["bye_ok"] and net["codec"] == "PCMU" and net["down"] > 0):
        raise ValueError("SIP dialog did not complete")
    turns = record["turns"]
    if len(turns) != 3 or len(record["answers"]) != 3:
        raise ValueError("Expected three questions and three answers")
    for i, turn in enumerate(turns):
        if not turn.get("first_frame") or turn["first_audio_ms"] <= 0:
            raise ValueError("Missing or overlapping reply")
        start, end = turn["start_frame"], turn["end_frame"]
        stop = turns[i + 1]["start_frame"] if i < 2 else len(pcm)
        caller = speech_regions(pcm[start - 800 : stop, 0], RATE)
        agent = speech_regions(pcm[start - 800 : stop, 1], RATE)
        if not caller or not agent:
            raise ValueError("Empty audio segment")
        onset = start - 800 + agent[0][0]
        if (
            start - 800 + caller[-1][1] != end
            or onset != turn["first_frame"]
            or (onset - end) / 8 != turn["first_audio_ms"]
        ):
            raise ValueError("Dialogue timing does not match the recorded channels")
        if i < 2:
            left, right = turn["sent_frames"]
            payload = wire(pcm[left:right, 1])
            if (
                right > turns[i + 1]["start_frame"]
                or hashlib.sha256(payload).hexdigest() != turn["sent_pcmu_sha256"]
            ):
                raise ValueError("Caller input does not match the received audio")


async def run(lab, bridge, worker, root):
    root.mkdir(parents=True, exist_ok=False)
    cloud = lab.cloud
    goal, opening = (VISITOR, BEGIN) if cloud else (GOAL, OPEN)
    record = dict(
        utc=datetime.now(timezone.utc).isoformat(),
        synthetic=True,
        worker=worker,
        condition="live" if cloud else "H",
        cloud=cloud,
        route="sip",
        goal=goal,
        opening_objective=opening,
        followup_objective=FOLLOW,
        turns=[],
    )
    events = []
    pcm = np.zeros(((180 if cloud else 29) * RATE, 2), "<i2")
    headers = {"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]}
    try:
        if cloud:
            from control.budget import CloudMeter
            from workers.cloud import LEDGER
            meter = CloudMeter(LEDGER)
            try:
                # Three capped, audio-only caller replies. The agent meters its own work separately.
                meter.reserve("openai", 500_000, "realtime-caller")
            finally:
                meter.close()
            info = await lab.start(worker, "live", eagerness="high")
        else:
            info = await lab.start(worker, "H")
            lab.budget.reserve("caller-" + secrets.token_hex(8), "livekit_realtime")
        async with (
            asyncio.timeout(182 if cloud else 32),
            asyncio.timeout(150 if cloud else RT_SECONDS) as deadline,
            aiohttp.ClientSession() as client,
            client.ws_connect(
                "wss://api.openai.com/v1/realtime?model=" + CALLER_MODEL, headers=headers
            ) as ws,
        ):
            record["caller"] = await setup(ws, goal)
            async with bridge.connect(info) as call:
                record["network"] = call.stats
                data = await converse(call, ws, record["turns"], pcm, deadline,
                    request=partial(ask, goal=goal, opening=opening),
                    session=lab.active_info if cloud else None)
        sf.write(root / "call.wav", data, RATE, subtype="PCM_16")
        record.update(recording_sha256=digest(root / "call.wav"), samples=len(data))
        events = await lab.stop()
        record["answers"] = [e["text"] for e in events if e["event"] == "answer" and e["text"]]
        check(data, record)
        record["complete"] = True
        for turn, answer in zip(record["turns"], record["answers"], strict=True):
            print(worker, turn["question"], answer, turn["first_audio_ms"])
    except Exception as exc:
        record.update(complete=False, failure=type(exc).__name__)
        sent = record.get("network", {}).get("up", 0) * 160
        if sent and "recording_sha256" not in record:
            sf.write(root / "partial.wav", pcm[:sent], RATE, subtype="PCM_16")
        raise
    finally:
        events = events or await lab.stop()
        save_json(root / "record.json", record)
        with (root / "events.jsonl").open("w") as f:
            for e in events:
                print(json.dumps(e), file=f)


async def main(args):
    folder = "cloud/visitor" if args.cloud else "dialogue"
    async with (
        database() as redis,
        Lab(paid=True, redis=redis, meter_speech=not args.cloud,
            cloud=args.cloud, interactive=args.cloud, pcm=args.cloud) as lab,
        Bridge(lab, short_buffer=args.cloud) as bridge,
    ):
        for worker in args.workers:
            await run(lab, bridge, worker, OUT / folder / (worker + args.suffix))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--paid", required=True, action="store_true")
    cli.add_argument("--cloud", action="store_true", help="Open-ended SIP visitor on the cloud-only agent")
    cli.add_argument(
        "--workers", nargs="+", choices=["livekit", "pipecat"], default=["livekit", "pipecat"]
    )
    cli.add_argument("--suffix", default="")
    args = cli.parse_args()
    if args.suffix and not args.suffix.isdigit():
        cli.error("Use a numeric retry suffix.")
    asyncio.run(main(args))
