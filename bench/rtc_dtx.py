"""Offline WebRTC transport diagnostic using four verified, synthetic speech clips.

A local native sender starts a phrase upon receipt of a particular 10 ms PCM
packet from the silent browser microphone. Both that packet's last sample and
the received speech belong to the same duplex recording. This measures a loop
through the uplink and the receiver, never one-way delay or answer quality.
"""

import argparse
import asyncio
import hashlib
import json
import math
import os
import secrets
import time
import wave
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from statistics import median

import numpy as np

from bench.marked_speech import recordings
from bench.scoring import speech_regions

ROOT = Path(__file__).resolve().parents[1]
PHRASES = ("plain", "emphasis", "strong", "arithmetic")
RATE = 48000
SOURCE_RATE = 24000
ARMS = ("default", "off")


@dataclass(frozen=True)
class Cue:
    phrase: str
    frame: int  # Exclusive end of the triggering microphone packet at 48 kHz.
    pcm: bytes  # 24 kHz, mono PCM16.

    @property
    def end(self):
        return self.frame + len(self.pcm)  # 2 bytes per sample and 2:1 rate ratio.


def schedule(bank, order):
    cues = []
    previous = 0
    for name in order:
        pcm, = bank[name]
        # Same leading trim as Adaptive.synthesize, retaining 8 ms before onset.
        sound = np.flatnonzero(np.abs(np.frombuffer(pcm, "<i2").astype(np.int32)) > 140)
        if not len(sound):
            raise ValueError("Silent source")
        start = max(0, int(sound[0]) - 192)
        frame = ((previous + 479) // 480 + 250) * 480
        cue = Cue(name, frame, pcm[2 * start:])
        previous = cue.end
        cues.append(cue)
    return cues


def publish_options(arm):
    if arm not in ARMS:
        raise ValueError("Unknown arm")
    return {} if arm == "default" else {"dtx": False}


def packet_end(data, expected):
    if len(data) != 968 or data[:4] != b"PCM1" or int.from_bytes(data[4:8], "little") != expected:
        raise ValueError("Invalid or discontinuous PCM sequence")
    return (expected + 1) * 480


def interval(a, b):
    """RTCStats timestamps only for RTP rates. Buffer delay is cumulative sample-seconds."""
    if any(a[key] != b[key] for key in ("peer", "id", "ssrc")):
        raise ValueError("Receiver changed")

    def diff(key):
        n = b[key] - a[key]
        if n < 0 or not math.isfinite(n):
            raise ValueError(f"Counter reset for {key}")
        return n

    ms = diff("timestamp")
    if not ms or not diff("frames"):
        raise ValueError("Empty stats interval")
    count = diff("jitterBufferEmittedCount")

    def average(key):
        return round(1000 * diff(key) / count, 3) if count else None

    return dict(
        elapsed_ms=round(ms, 3),
        packets=diff("packetsReceived"),
        packets_per_s=round(diff("packetsReceived") * 1000 / ms, 3),
        lost=b["packetsLost"] - a["packetsLost"],  # May decrease when late packets arrive.
        discarded=diff("packetsDiscarded"),
        emitted=count,
        mean_buffer_ms=average("jitterBufferDelay"),
        target_ms=average("jitterBufferTargetDelay"),
        jitter_at_end_ms=round(1000 * b["jitter"], 3),
        concealed_samples=diff("concealedSamples"),
        silent_concealed_samples=diff("silentConcealedSamples"),
    )


def inspect_return(stereo, cues, gaps):
    if gaps:
        raise ValueError("Recorder discontinuity")
    if stereo.ndim != 2 or stereo.shape[1] != 2 or np.any(stereo[:, 0]):
        raise ValueError("Expected a silent synthetic input channel")
    regions = speech_regions(stereo[:, 1], RATE)
    rows = []
    for cue in cues:
        # Reserve a quiet interval for independent RTP cadence measurements.
        bound = cue.end + RATE
        if len(stereo) < bound:
            raise ValueError("Incomplete recording")
        hits = [(a, b) for a, b in regions if cue.frame <= a and b <= bound]
        if not hits:
            raise ValueError(f"Missing or late speech for {cue.phrase}")
        pad = SOURCE_RATE // 5
        ref = np.pad(np.frombuffer(cue.pcm, "<i2"), pad)
        spans = speech_regions(ref, SOURCE_RATE)
        if not spans:
            raise ValueError("No reference speech")
        start, end = hits[0][0], hits[-1][1]
        left, right = spans[0][0] - pad, spans[-1][1] - pad
        rows.append(dict(
            phrase=cue.phrase, trigger_frame=cue.frame, first_frame=start, last_exclusive_frame=end,
            onset_ms=(start - cue.frame) / 48, tail_ms=(end - cue.frame) / 48,
            reference_onset_ms=left / 24, reference_tail_ms=right / 24,
            span_change_ms=(end - start) / 48 - (right - left) / 24,
            regions=hits,
        ))
    if [hit for row in rows for hit in row["regions"]] != regions:
        raise ValueError("Unexpected speech outside the response windows")
    return rows


def summarize(calls):
    pairs = {}
    details = {}
    for call in calls:
        for t in call["turns"]:
            key = call["block"], t["phrase"]
            group = pairs.setdefault(key, {})
            if call["arm"] in group:
                raise ValueError("Duplicate pair member")
            group[call["arm"]] = t
    if not pairs or any(set(group) != set(ARMS) for group in pairs.values()):
        raise ValueError("Incomplete pair")
    paired = [
        dict(
            block=k[0], phrase=k[1],
            off_minus_default_ms=g["off"]["onset_ms"] - g["default"]["onset_ms"],
            off_minus_default_span_ms=g["off"]["span_change_ms"] - g["default"]["span_change_ms"],
            off_minus_default_idle_pps=round(
                g["off"]["quiet"]["packets_per_s"] - g["default"]["quiet"]["packets_per_s"], 3
            ),
        )
        for k, g in pairs.items()
    ]
    for arm in ARMS:
        trials = [p[arm] for p in pairs.values()]
        buffers = [t["response"]["mean_buffer_ms"] for t in trials]
        details[arm] = dict(
            observations=len(trials),
            median_onset_ms=median(t["onset_ms"] for t in trials),
            median_idle_packets_per_s=median(t["quiet"]["packets_per_s"] for t in trials),
            median_response_buffer_ms=median(buffers) if None not in buffers else None,
            response_concealed_samples=sum(t["response"]["concealed_samples"] for t in trials),
            max_abs_span_change_ms=max(abs(t["span_change_ms"]) for t in trials),
        )
    return dict(
        diagnostic="Trigger packet end to received speech on the 48 kHz duplex recording",
        arms=details, pairs=paired,
        median_off_minus_default_ms=median(p["off_minus_default_ms"] for p in paired),
        median_off_minus_default_idle_pps=median(p["off_minus_default_idle_pps"] for p in paired),
    )


async def send_phrase(source, cue, received):
    """Use the normal guarded 10 ms writes. Sender timings never enter the browser metric."""
    from livekit import rtc

    from workers.playout import Destination

    row = dict(phrase=cue.phrase, trigger_frame=cue.frame, peak_capture_ms=0)

    async def capture(native, part):
        voiced = "first_voiced" not in row and max(map(abs, part.data), default=0) > 400
        queued = native.queued_duration
        before = time.monotonic_ns()
        await native.capture_frame(part)
        wait = (time.monotonic_ns() - before) / 1e6
        row["peak_capture_ms"] = max(row["peak_capture_ms"], wait)
        if voiced or "first" not in row:
            state = dict(submit_after_packet_ms=(before - received) / 1e6,
                         capture_ms=wait, queued_ms=1000 * queued)
            row.setdefault("first", state)
            if voiced:
                row["first_voiced"] = state

    sink = Destination(source, capture, rtc.AudioSource.clear_queue)
    try:
        # Only the final partial 10 ms quantum needs padding. Idle intervals
        # deliberately have no writes, just like the live agent.
        pcm = cue.pcm + bytes(-len(cue.pcm) % 480)
        await sink.write(rtc.AudioFrame(pcm, SOURCE_RATE, 1, len(pcm) // 2))
        await source.wait_for_playout()
    finally:
        await sink.close()
    return row


async def drive(room, source, cues, sender):
    async def reply(cue, received):
        sender["writes"].append(await send_phrase(source, cue, received))

    queue = asyncio.Queue()
    targets = {cue.frame: cue for cue in cues}

    @room.on("data_received")
    def receive(packet):
        if packet.topic == "pcm" and packet.participant and packet.participant.identity == "caller":
            queue.put_nowait((packet.data, time.monotonic_ns()))

    try:
        async with asyncio.TaskGroup() as tasks:
            writer = None
            sequence = 0
            while True:
                data, received = await queue.get()
                if data == b"PCM?":
                    await room.local_participant.publish_data(
                        b"PCM!", reliable=True, destination_identities=["caller"]
                    )
                    continue
                frame = packet_end(data, sequence)
                sequence += 1
                sender["packets"] = sequence
                if frame in targets:
                    if writer and not writer.done():
                        raise RuntimeError("Overlapping sender writes")
                    writer = tasks.create_task(reply(targets[frame], received))
    finally:
        room.off("data_received", receive)


async def capture_page(page, site, endpoint, cues, wav, record):
    from bench.device import MIC

    async def local(route):
        url = route.request.url
        # Only the unmodified page sees these UI capability flags. The
        # controller has no API routes, providers, workers or session broker.
        if url == site.url + "/api/status":
            return await route.fulfill(json=dict(cloud=True, paid=True, pcm=True, clips={}))
        if url == site.url + "/api/start":
            if route.request.post_data_json.get("clip") != "mic":
                raise ValueError("Wrong microphone path")
            return await route.fulfill(json=endpoint)
        if url in (site.url + "/api/session", site.url + "/api/report"):
            return await route.fulfill(json=[])
        signaling = endpoint["url"].replace("ws://", "http://", 1)
        if url.startswith((site.url + "/", "blob:" + site.url + "/", signaling + "/")):
            return await route.continue_()
        await route.abort()

    async def snapshot(frame):
        await page.wait_for_function("limit => framesSeen >= limit", arg=frame, timeout=10000)
        rows = await page.evaluate("inboundStats()")
        if len(rows) != 1:
            raise RuntimeError("Expected a single audio receiver")
        return rows[0]

    await page.route("**/*", local)
    await page.goto(site.url)
    await page.wait_for_selector("#call:enabled", timeout=10000)
    await page.select_option("#worker", "livekit")
    await page.evaluate(MIC)
    await page.click("#call")
    await page.wait_for_function(
        "['Listening','Could not connect','Call ended'].includes("
        "document.querySelector('#phase').textContent)",
        timeout=20000,
    )
    if await page.inner_text("#phase") != "Listening":
        raise RuntimeError("Could not start local capture")
    for cue in cues:
        record["inbound"].append([
            await snapshot(cue.frame - 60000),  # 1.25 s before trigger
            await snapshot(cue.frame - 12000),  # 0.25 s before trigger
            await snapshot(cue.end + RATE),     # 1 s after the source duration
        ])
    await page.click("#call")
    await page.wait_for_function("document.querySelector('#call').textContent==='Start call'")
    async with page.expect_download() as download:
        await page.click("#save")
    await (await download.value).save_as(wav)
    record.update(await page.evaluate("() => ({framesSeen,gaps,callbackDelays})"))


def analyze(record, wav, cues):
    with wave.open(str(wav)) as f:
        if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (RATE, 2, 2):
            raise ValueError("Unexpected recording format")
        stereo = np.frombuffer(f.readframes(f.getnframes()), "<i2").reshape(-1, 2)
    if len(stereo) != record["framesSeen"]:
        raise ValueError("Capture length mismatch")
    rows = inspect_return(stereo, cues, record["gaps"])
    for row, (a, b, c), sent in zip(rows, record["inbound"], record["sender"]["writes"], strict=True):
        if sent["trigger_frame"] != row["trigger_frame"] or "first_voiced" not in sent:
            raise ValueError("Missing voiced submission")
        # framesSeen advances in 2048-sample blocks. Leave a two-block
        # margin between the last idle snapshot and the packet trigger.
        if b["frames"] >= row["trigger_frame"] - 4096 or c["frames"] < row["last_exclusive_frame"]:
            raise ValueError("RTP snapshots do not bracket the response")
        row["quiet"] = interval(a, b)
        row["response"] = interval(b, c)
    return rows


def save(path, item):
    with path.open("x") as out:
        json.dump(item, out, indent=2, allow_nan=False)
        out.write("\n")


async def attempt(lab, site, browser, block, arm, cues, out):
    from livekit import rtc

    name = f"{block}-{arm}"
    session = "dtx-" + secrets.token_hex(8)
    wav = out / (name + ".wav")
    sender = dict(packets=0, writes=[])
    record = dict(block=block, arm=arm, sender=sender, inbound=[])
    try:
        async with AsyncExitStack() as stack, asyncio.timeout(60):
            page = await browser.new_page()
            stack.push_async_callback(page.close)
            room = rtc.Room()
            source = rtc.AudioSource(SOURCE_RATE, 1, queue_size_ms=60)
            stack.push_async_callback(source.aclose)
            await room.connect(lab.url, lab.token(session, "agent-dtx"))
            stack.push_async_callback(room.disconnect)
            track = rtc.LocalAudioTrack.create_audio_track("voice", source)
            options = rtc.TrackPublishOptions(
                source=rtc.TrackSource.SOURCE_MICROPHONE, **publish_options(arm)
            )
            if options.HasField("dtx") != (arm == "off") or options.HasField("red"):
                raise RuntimeError("Unexpected native publisher options")
            await room.local_participant.publish_track(track, options)
            endpoint = dict(room=session, url=lab.url, token=lab.token(session, "caller"), seconds=None)
            async with asyncio.TaskGroup() as tasks:
                pump = tasks.create_task(drive(room, source, cues, sender))
                await capture_page(page, site, endpoint, cues, wav, record)
                pump.cancel()
        record["wav_sha256"] = hashlib.sha256(wav.read_bytes()).hexdigest()
        record["turns"] = analyze(record, wav, cues)
    except BaseException as exc:
        # Preserve partial diagnostics without serializing SDK errors or tokens.
        record["failed"] = type(exc).__name__
        raise
    finally:
        save(out / (name + ".json"), record)
    print(name, "onset ms", [t["onset_ms"] for t in record["turns"]], flush=True)
    return record


async def run(out):
    from importlib.metadata import version

    from playwright.async_api import async_playwright

    from control.rooms import Lab, child_env
    from control.site import Site

    bank = recordings(ROOT / "runs/marked-speech-01")
    out.mkdir(parents=True, exist_ok=False)
    site = Site()
    site.dist = ROOT / "client/dist"
    site.serve_fixtures = False
    calls = []
    async with Lab() as lab, site, async_playwright() as pw:
        if not lab.url.startswith("ws://127.0.0.1:") or not site.url.startswith("http://127.0.0.1:"):
            raise RuntimeError("Only loopback is supported")
        browser = await pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM_PATH"), env=child_env(),
            args=["--mute-audio", "--use-fake-device-for-media-stream",
                  "--autoplay-policy=no-user-gesture-required", "--no-proxy-server"],
        )
        try:
            save(out / "plan.json", dict(
                diagnostic="Local RTC sender. No recognition, generation, answers or providers.",
                livekit_server=lab.server_version, livekit=version("livekit"), chromium=browser.version,
                sample_rate=RATE, source_rate=SOURCE_RATE, source_queue_ms=60,
                delivery="End of 10 ms microphone packet to first detected returned speech",
                caveat="Includes data uplink. RTC counter averages apply to whole intervals.",
                publication={arm: publish_options(arm) for arm in ARMS},
                source_pcm_sha256={s: hashlib.sha256(bank[s][0]).hexdigest() for s in PHRASES},
                order=[ARMS, ARMS[::-1]], phrase_order=[PHRASES, PHRASES[::-1]],
            ))
            for block, arms in enumerate((ARMS, ARMS[::-1]), 1):
                cues = schedule(bank, PHRASES if block == 1 else PHRASES[::-1])
                for arm in arms:
                    calls.append(await attempt(lab, site, browser, block, arm, cues, out))
        finally:
            await browser.close()
    report = summarize(calls)
    save(out / "summary.json", report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="New directory for captures and transport diagnostics")
    asyncio.run(run(parser.parse_args().out))
