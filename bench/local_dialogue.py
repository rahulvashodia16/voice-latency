"""An independent local AI makes three decisions using only the audio returned over SIP."""

import argparse
import asyncio
import audioop
import hashlib
import json
import struct
import time
from contextlib import asynccontextmanager
from pathlib import Path

import aiohttp
import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from bench.dialogue import RATE, check, converse
from bench.fixtures import speak
from bench.run import digest, save_json
from bench.sip import Bridge, database
from control.rooms import ROOT, Lab, child_env, terminate
from workers.common import LOCAL_MODEL

GOAL = """You are a visitor phoning a planetarium. You are taking your six-year-old niece on Sunday.
Plan the outing. Find out what you need to know about the show, timing and cost for the two of you.
Ask one short, natural question each time it is your turn. Follow up on what the person said.
You are the caller. Speak only your next question. No stage directions or names."""
NOTES = """The public planetarium show lasts forty minutes. On Sundays the doors open at ten in
the morning and the show starts at half past ten. Adults pay eight pounds and children pay three
pounds. Tickets are sold at the entrance."""


def returned_pcm(payload):
    decoded = np.frombuffer(audioop.ulaw2lin(payload, 2), dtype="<i2")
    x = resample_poly(decoded.astype("float32"), 2, 1)
    return x.clip(-32768, 32767).astype("<i2").tobytes()


@asynccontextmanager
async def visitor(*, token_limit=70, attempts=None):
    # An independent model and recognizer stay warm between this visitor's turns.
    # They receive no receptionist notes, transcripts, generated text or events.
    host = Lab(local=True, interactive=True)
    host.adapter = None
    ears = None
    try:
        auth = await host._start_model(GOAL)
        ears = await asyncio.create_subprocess_exec(
            ROOT / "workers/pipecat/.venv/bin/python",
            "-m",
            "bench.visitor_transcriber",
            env=child_env(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        if await asyncio.wait_for(ears.stdout.readline(), timeout=20) != b"ready\n":
            raise RuntimeError("Caller transcription failed to start")
        async with aiohttp.ClientSession(
            headers={"Authorization": "Bearer " + auth["api_key"]},
            timeout=aiohttp.ClientTimeout(total=16),
        ) as client:

            async def ask(messages, heard, final=False):
                words = ""
                retry = False
                signature = None
                if heard:
                    raw = returned_pcm(heard)
                    signature = hashlib.sha256(raw).hexdigest()
                    ears.stdin.write(struct.pack("<I", len(raw)) + raw)
                    await ears.stdin.drain()
                    receipt = json.loads(await asyncio.wait_for(ears.stdout.readline(), timeout=10))
                    words, retry = receipt["text"], receipt["retry"]
                    if not words:
                        raise ValueError("No words in returned telephone audio")
                messages.append(dict(role="user", content=words or "The call has connected."))
                async with client.post(
                    auth["base_url"] + "/chat/completions",
                    json=dict(
                        model=LOCAL_MODEL, messages=messages, temperature=0, max_tokens=token_limit
                    ),
                ) as response:
                    response.raise_for_status()
                    choice = (await response.json())["choices"][0]
                    reply = choice["message"]["content"].strip()
                if attempts is not None:
                    attempts.append(
                        dict(
                            heard=words,
                            acoustic_retry=retry,
                            reply=reply,
                            finish=choice.get("finish_reason"),
                            received_pcm_sha256=signature,
                        )
                    )
                if (
                    not reply
                    or reply.startswith("-")
                    or "[[" in reply
                    or choice["finish_reason"] == "length"
                ):
                    raise ValueError(
                        "Invalid caller utterance (finish=" + str(choice.get("finish_reason")) + ")"
                    )
                messages.append(dict(role="assistant", content=reply))
                x = resample_poly(await asyncio.to_thread(speak, reply, "Daniel", 165), 1, 6)
                samples = (x * 24576 / max(0.01, np.max(np.abs(x)))).astype("<i2")
                return (
                    samples,
                    reply,
                    dict(heard=words, acoustic_retry=retry, received_pcm_sha256=signature),
                )

            yield ask
    finally:
        await terminate(ears)
        await terminate(host.model)
        host.budget.close()


async def scenario(bridge, worker, out, eagerness, *, token_limit=70):
    lab = bridge.lab
    record = dict(
        worker=worker,
        synthetic=True,
        route="sip",
        caller_model=LOCAL_MODEL,
        model=lab.answer_profile if lab.cloud else lab.local_model,
        strategy=lab.cloud_strategy if lab.cloud else "local",
        isolated_input=lab.isolated_input,
        preview_asr=lab.preview_asr,
        voice="Daniel",
        adapter=digest(lab.adapter) if lab.adapter else None,
        reference=lab.reference,
        short_buffer=bridge.binary.name == "sip-loopback-short",
        caller_adapter=None,
        caller_token_limit=token_limit,
        caller_attempts=[],
        goal=GOAL,
        notes=NOTES,
        eagerness=eagerness,
        turns=[],
    )
    messages = [dict(role="system", content=GOAL)]
    info = await lab.start(worker, "live", notes=NOTES, eagerness=eagerness)

    # The watchdog may stop an idle or failed guest before the driver exits.
    # Keep the original list, detached by Lab.stop. Only the offline benchmark
    # retains this reference, never the next session or the interactive app.
    collected = lab.active.events
    status = lab.active_info

    async def heartbeat():
        while lab.active:
            lab.active_info["heartbeat"] = time.monotonic()
            await asyncio.sleep(2)

    beat = asyncio.create_task(heartbeat())
    pcm = np.zeros((RATE * 180, 2), dtype="<i2")
    call = None
    problem = None
    try:
        async with (
            visitor(token_limit=token_limit, attempts=record["caller_attempts"]) as ask,
            bridge.connect(info) as call,
        ):
            data = await converse(
                call, messages, record["turns"], pcm, None, request=ask, reply_limit=16
            )
    except Exception as exc:
        # A rejected utterance must leave its earlier audio and decoder verdict
        # inspectable without turning the partial dialogue into a success.
        problem = exc
        record["failed"] = type(exc).__name__
        active = np.flatnonzero(pcm.any(axis=1))
        size = int(active[-1]) + 1 if active.size else 1
        if isinstance(exc, TimeoutError) and record["turns"]:
            size = max(size, record["turns"][-1]["end_frame"] + 16 * RATE)
        data = pcm[:size]
    finally:
        beat.cancel()
        await asyncio.gather(beat, return_exceptions=True)
        events = await lab.stop(info["room"]) or list(collected)
        record["stop_reason"] = status.get("reason")
    record["network"] = call.stats if call else {}
    record["events"] = events
    record["reserved"] = [e["micros"] for e in events if e["event"] == "reservations"]
    record["answers"] = [e["text"] for e in events if e["event"] == "answer" and e.get("text")]
    record["recognized"] = [e["text"] for e in events if e["event"] == "final" and e.get("text")]
    file = out / f"{worker}.flac"
    sf.write(file, data, RATE, subtype="PCM_16")
    record["recording_sha256"] = digest(file)
    record["samples"] = len(data)
    if not problem:
        try:
            check(data, record)
        except Exception as exc:
            problem = exc
            record["failed"] = type(exc).__name__
    save_json(file.with_suffix(".json"), record)
    if problem:
        raise problem
    for turn, answer in zip(record["turns"], record["answers"], strict=True):
        print(worker, turn["question"], answer, turn["first_audio_ms"], flush=True)


def validate(args):
    if args.large and args.adapter:
        raise ValueError("2B adapters are incompatible with the 4B model")
    if bool(args.cloud) != args.paid:
        raise ValueError("A provider comparison requires --cloud STRATEGY together with --paid")
    if args.cloud and (
        args.adapter or args.large or args.reference or args.eagerness not in {"low", "medium", "high"}
    ):
        raise ValueError("Provider calls require ordinary eagerness and no on-device overrides")
    if args.adapter and not args.adapter.is_file():
        raise ValueError("Missing local adapter")


async def main(args):
    validate(args)
    args.out.mkdir(exist_ok=False, parents=True)
    async with (
        database() as redis,
        Lab(
            redis=redis,
            local=not args.cloud,
            interactive=True,
            large=args.large,
            cloud=bool(args.cloud),
            paid=args.paid,
            cloud_strategy=args.cloud or "overlap",
            isolated_input=args.isolated_input,
            preview_asr=args.preview_asr,
        ) as lab,
        Bridge(lab, short_buffer=args.short_buffer) as bridge,
    ):
        lab.reference = args.reference
        lab.adapter = args.adapter
        failures = []
        for worker in args.worker:
            try:
                await scenario(bridge, worker, args.out, args.eagerness, token_limit=args.caller_tokens)
            except Exception as error:
                print(
                    worker,
                    "failed",
                    type(error).__name__,
                    str(error) if isinstance(error, ValueError) else "",
                    flush=True,
                )
                failures.append(worker)
        if failures:
            raise RuntimeError(f"Visitor failures: {failures}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    from workers.common import PREVIEW_ASR
    parser.add_argument("--preview-asr", choices=PREVIEW_ASR)
    parser.add_argument("--isolated-input", action="store_true", help="Disable LiveKit echo warmup on the independent digital feed")
    parser.add_argument(
        "--large", action="store_true", help="Use the 4B model on the receiving end only"
    )
    parser.add_argument(
        "--cloud",
        choices=["assisted", "local-voice", "adaptive", "overlap"],
        help="Use a cloud receptionist and the same independent on-device caller",
    )
    parser.add_argument(
        "--paid", action="store_true", help="Authorize paid cloud reception for this run"
    )
    parser.add_argument(
        "--caller-tokens",
        type=int,
        default=70,
        choices=[70, 160],
        help="Maximum generated question length",
    )
    parser.add_argument(
        "--adapter", type=Path, help="Apply an optional local 2B adapter to the receptionist only"
    )
    parser.add_argument(
        "--reference", action="store_true", help="Use the reference-following instructions"
    )
    parser.add_argument(
        "--short-buffer", action="store_true", help="Compare the optional smaller SIP buffer"
    )
    parser.add_argument(
        "--worker", nargs="+", choices=["livekit", "pipecat"], default=["livekit", "pipecat"]
    )
    parser.add_argument(
        "--eagerness", choices=["low", "medium", "high", "adaptive", "balanced"], default="balanced"
    )
    asyncio.run(main(parser.parse_args()))
