"""Local bidirectional Media Streams simulation. No SIP accounts or PSTN calls."""

from __future__ import annotations

import argparse
import asyncio
import audioop  # Python 3.12 is pinned for the reference G.711 implementation.
import json
import random
import secrets
import time
from base64 import b64decode, b64encode
from contextlib import AsyncExitStack
from pathlib import Path

import aiohttp
import numpy as np
import soundfile as sf
from aiohttp import web
from scipy.signal import resample_poly

from bench.fixtures import FIXTURES
from bench.peer import Peer
from bench.run import OUT, execute, save_json
from bench.scoring import speech_regions
from control.rooms import port

# rate, one-way propagation, uniform jitter range (ms), silence replacement probability
ROUTES = {"pcm": (16000, 0, 0, 0), "pcmu": (8000, 0, 0, 0), "impaired": (8000, 50, 8, 0.01)}
FRAME_MS = 20
REPLY_MS = 200


def format_for(rate):
    return dict(
        encoding="audio/x-mulaw" if rate == 8000 else "audio/x-linear16", sampleRate=rate, channels=1
    )


def encode(pcm, rate):
    if len(pcm) != rate // 25:
        raise ValueError("Expected a mono 20 ms frame")
    return b64encode(audioop.lin2ulaw(pcm, 2) if rate == 8000 else pcm).decode("ascii")


def decode(payload, rate):
    data = b64decode(payload, validate=True)
    if len(data) != (160 if rate == 8000 else 640):
        raise ValueError("Invalid media packet")
    return audioop.ulaw2lin(data, 2) if rate == 8000 else data


def read_clip(clip, rate):
    audio, sr = sf.read(FIXTURES / (clip + ".wav"))
    return np.clip(np.rint(32768 * resample_poly(audio, rate, sr)), -32768, 32767).astype("<i2")


async def wait_until(at):
    await asyncio.sleep(max(0, at - time.monotonic()))


class Phone:
    def __init__(self, route="pcmu"):
        self.route = route

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    async def capture(self, info, clip, end, *, interrupt=None):
        if interrupt is not None:
            raise ValueError("Interruptions are measured in the browser")
        rate, delay, jitter, loss = ROUTES[self.route]
        frame = rate // 50
        sid = secrets.token_hex(16)
        audio = read_clip(clip, rate)
        offset = 40 * frame
        end = offset + round(end * rate / 48000)
        length = end + rate * (12 if info else 3)
        pcm = np.zeros((length, 2), "<i2")
        pcm[offset : offset + len(audio), 0] = audio
        play = 0
        last = 0
        ready = asyncio.Event()
        ack = asyncio.Event()
        failed = []
        stats = dict(
            up=0,
            down=0,
            up_lost=0,
            down_lost=0,
            marks=0,
            one_way_ms=delay,
            jitter_ms=jitter,
            loss_probability=loss,
            frame_ms=FRAME_MS,
            format=format_for(rate),
        )
        up, down = random.Random(clip + "-up"), random.Random(clip + "-down")
        url = f"http://127.0.0.1:{port()}"
        peer = None

        async def gateway(request):
            if request.headers.get("Authorization") != f"Bearer {sid}":
                raise web.HTTPForbidden()
            ws = web.WebSocketResponse(max_msg_size=4096)
            await ws.prepare(request)
            stream = None

            async def transmit():
                async def send(packet):
                    await ws.send_json(
                        dict(event="media", streamSid=sid, media=dict(payload=encode(packet, rate)))
                    )

                if peer:
                    async for item in peer.stream:
                        await send(bytes(item.frame.data))
                else:
                    response = read_clip("dev-short-01", rate)
                    trim = int(np.flatnonzero(abs(response) > 200)[0])
                    packet0 = time.monotonic() + REPLY_MS / 1000
                    for i in range(0, len(response) - trim, frame):
                        await wait_until(packet0 + i / rate)
                        await send(
                            response[trim + i : trim + i + frame].tobytes().ljust(2 * frame, b"\0")
                        )
                    await ws.send_json(dict(event="mark", streamSid=sid, mark={"name": "answer-end"}))

            try:
                connected = await ws.receive_json()
                start = await ws.receive_json()
                if (
                    connected["event"] != "connected"
                    or start["event"] != "start"
                    or start["streamSid"] != sid
                    or start["start"]["mediaFormat"] != format_for(rate)
                ):
                    raise ValueError("Unexpected stream format")
                if peer:
                    stream = asyncio.create_task(transmit())
                ready.set()
                expected = 0
                async for message in ws:
                    msg = message.json()
                    if msg["streamSid"] != sid:
                        raise ValueError("Mixed streams")
                    if msg["event"] == "stop":
                        break
                    if msg["event"] == "mark":
                        if msg["mark"]["name"] == "answer-end":
                            stats["marks"] += 1
                            ack.set()
                        continue
                    part = msg["media"]
                    if msg["event"] != "media" or int(part["timestamp"]) != expected * FRAME_MS:
                        raise ValueError("Media clock discontinuity")
                    payload = decode(part["payload"], rate)
                    expected += 1
                    if peer:
                        await peer.put(payload)
                    elif stream is None and expected * frame >= end:
                        stream = asyncio.create_task(transmit())
                    if stream and stream.done():
                        stream.result()
            except Exception as exc:
                failed.append(exc)
                ready.set()
            finally:
                if stream:
                    stream.cancel()
                    (result,) = await asyncio.gather(stream, return_exceptions=True)
                    if isinstance(result, Exception):
                        failed.append(result)
                await ws.close()
            return ws

        async def receive(ws):
            nonlocal last, play
            async for msg in ws:
                entry = msg.json()
                if entry["streamSid"] != sid:
                    raise ValueError("Unexpected return stream")
                if entry["event"] == "mark":
                    await wait_until(started + play / rate)
                    await ws.send_json(entry)
                elif entry["event"] == "clear":
                    play = round((time.monotonic() - started) * rate)
                    pcm[play:, 1] = 0
                    last = min(last, play)
                elif entry["event"] == "media":
                    buf = decode(entry["media"]["payload"], rate)
                    stats["down"] += 1
                    when = time.monotonic() - started + (delay + down.uniform(-jitter, jitter)) / 1000
                    # Sequential playout cannot precede arrival or overlap an earlier packet.
                    play = max(play, round(when * rate))
                    if play + frame > length:
                        break
                    if down.random() < loss:
                        stats["down_lost"] += 1
                    else:
                        pcm[play : play + frame, 1] = np.frombuffer(buf, "<i2")
                        if audioop.rms(buf, 2) > 190:
                            last = play + frame
                    play += frame
                else:
                    raise ValueError("Unexpected event")

        async with asyncio.timeout(24), AsyncExitStack() as stack:
            if info:
                peer = await stack.enter_async_context(Peer(info, rate))
            app = web.Application()
            app.router.add_get("/media", gateway)
            service = web.AppRunner(app, access_log=None)
            await service.setup()
            stack.push_async_callback(service.cleanup)
            await web.TCPSite(service, "127.0.0.1", int(url.rsplit(":", 1)[1])).start()
            session = await stack.enter_async_context(aiohttp.ClientSession())
            ws = await stack.enter_async_context(
                session.ws_connect(
                    url + "/media", headers={"Authorization": f"Bearer {sid}"}, max_msg_size=4096
                )
            )
            await ws.send_json(dict(event="connected", protocol="Call", version="1.0.0"))
            await ws.send_json(
                dict(
                    event="start",
                    sequenceNumber="1",
                    streamSid=sid,
                    start=dict(streamSid=sid, tracks=["inbound"], mediaFormat=format_for(rate)),
                )
            )
            await asyncio.wait_for(ready.wait(), 3)
            started = time.monotonic()
            incoming = asyncio.create_task(receive(ws))
            try:
                for i in range(length // frame):
                    if failed:
                        raise failed[0]
                    if incoming.done():
                        incoming.result()
                        raise ConnectionError("Gateway disconnected")
                    pos = i * frame
                    block = pcm[pos : pos + frame, 0].tobytes()
                    await wait_until(
                        started + (i + 1) * 0.020 + (delay + up.uniform(-jitter, jitter)) / 1000
                    )
                    if up.random() < loss:
                        stats["up_lost"] += 1
                        block = bytes(frame * 2)
                    stats["up"] += 1
                    await ws.send_json(
                        dict(
                            event="media",
                            streamSid=sid,
                            sequenceNumber=str(i + 2),
                            media=dict(
                                track="inbound",
                                chunk=str(i + 1),
                                timestamp=str(i * 20),
                                payload=encode(block, rate),
                            ),
                        )
                    )
                    elapsed = round((time.monotonic() - started) * rate)
                    if (
                        (last > end and elapsed - last > rate * 1.12)
                        or elapsed - end > rate * 10.2
                        or ack.is_set()
                    ):
                        break
                await ws.send_json(dict(event="stop", streamSid=sid, sequenceNumber=str(i + 3), stop={}))
                await asyncio.wait_for(incoming, 2)
            finally:
                incoming.cancel()
                await asyncio.gather(incoming, return_exceptions=True)
        if failed:
            raise failed[0]
        captured = pcm[: max(elapsed, play)]
        return dict(
            rate=rate, inputEnd=end, offset=offset, samples=len(captured), network=stats
        ), captured


def schedule(conditions, blocks=5, *, routes=ROUTES):
    rows = []
    index = json.loads((FIXTURES / "index.json").read_text())
    rng = random.Random(20261217)
    for b in range(blocks):
        for clip in ["dev-simple-01", "dev-noise-01", "dev-pause-01", "dev-correction-01"]:
            pair = f"G{b + 1}-{clip}"
            section = [
                dict(
                    phase="phone",
                    session_block=f"G{b + 1}",
                    pair_id=pair,
                    worker=worker,
                    clip_id=clip,
                    category=clip.split("-")[1],
                    condition=condition,
                    semantic_vad_eagerness="n/a",
                    route=name,
                )
                for worker, condition in conditions.items()
                for name in routes
            ]
            if clip not in index:
                raise KeyError(clip)
            rng.shuffle(section)
            rows.extend(section)
    return [dict(trial_id=f"G{i:03}", **r) for i, r in enumerate(rows, 1)]


async def calibrate():
    root = OUT / "phone_calibration"
    root.mkdir(exist_ok=True, parents=True)
    index = json.loads((FIXTURES / "index.json").read_text())
    results = []
    for clip in ["dev-simple-01", "dev-noise-01", "dev-pause-01", "dev-correction-01"]:
        for name in ROUTES:
            meta, pcm = await Phone(name).capture(None, clip, index[clip]["end"])
            rate = meta["rate"]
            first = speech_regions(pcm[:, 1], rate)[0][0]
            gap = (first - meta["inputEnd"]) * 1000 / rate
            assert meta["network"]["marks"] == 1
            assert (
                REPLY_MS - 10 + 2 * ROUTES[name][1] - 2 * ROUTES[name][2]
                <= gap
                <= REPLY_MS + 90 + 2 * ROUTES[name][1]
            ), gap
            results.append(dict(clip=clip, route=name, gap_ms=gap, timer_ms=REPLY_MS, **meta))
            sf.write(root / f"{clip}-{name}.wav", pcm, rate)
            print(clip, name, gap, flush=True)
    save_json(root / "results.json", results)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument(
        "--paid", action="store_true", help="Run the workers. Default runs the free timed reply."
    )
    cli.add_argument("--freeze", type=Path, default=OUT / "freeze.json")
    cli.add_argument("--blocks", type=int, default=5, choices=range(1, 6))
    args = cli.parse_args()
    if args.paid:
        choices = json.loads(args.freeze.read_text())["conditions"]
        asyncio.run(
            execute(
                schedule(choices, args.blocks),
                OUT / "phone",
                paid=True,
                caller_factory=Phone,
                route="pcmu",
            )
        )
    else:
        asyncio.run(calibrate())
