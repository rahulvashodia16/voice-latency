"""Replay fixed test audio over authenticated SIP and inspect what reaches recognition."""

import argparse
import asyncio
import hashlib
import io
import json
import re
import shutil
from pathlib import Path

import numpy as np
import soundfile as sf

RATE = 16000
CALLERS = Path(__file__).with_name("callers")


async def capture(out, short_buffer=False):
    from scipy.signal import correlate, resample_poly

    from bench.device import read_inputs
    from bench.peer import Peer
    from bench.sip import Bridge, database
    from control.rooms import Lab

    out.mkdir(parents=True, exist_ok=False)
    # The far end receives only the test audio, never a timing or text hint.
    samples = [np.zeros(12000, dtype=np.float32)]
    clean = []
    records = []
    for name in ("conversation", "transfer"):
        _, clips = read_inputs(CALLERS / name / "input.json", 8000)
        _, wide = read_inputs(CALLERS / name / "input.json", 16000)
        clean.extend(wide)
        for i, clip in enumerate(clips, 1):
            records.append((name, i, sum(map(len, samples)), clip))
            samples.extend([clip, np.zeros(8400, dtype=np.float32)])
    pcm = np.zeros((sum(map(len, samples)), 2), dtype="<i2")
    pcm[:, 0] = np.rint(np.concatenate(samples) * 32767)
    chunks = []
    async with (
        database() as redis,
        Lab(redis=redis) as lab,
        Bridge(lab, short_buffer=short_buffer) as bridge,
    ):
        room = "asr-receive-check"
        info = dict(room=room, url=lab.url, token=lab.token(room, "observer"))

        async def collect():
            async with Peer(info) as receiver:
                if list(receiver.room.remote_participants) != [lab.caller_identity]:
                    raise ValueError("Unexpected participant")
                async for packet in receiver.stream:
                    chunks.append(bytes(packet.frame.data))
                    # Return the same frame immediately. No recognition or synthesis on this leg.
                    await receiver.put(chunks[-1])

        task = asyncio.create_task(collect())
        try:
            async with bridge.connect(info) as call:

                def complete(now, last):
                    if task.done():
                        task.result()
                        raise RuntimeError("Receive stream ended")
                    return False

                stereo = await call.stream(pcm, complete)
            network = call.stats
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    if not network["auth"] or not network["bye_ok"] or network["codec"] != "PCMU":
        raise ValueError("Incomplete telephone route")
    heard = np.frombuffer(b"".join(chunks), "<i2")
    path = out / "received.flac"
    sf.write(path, heard, RATE, subtype="PCM_16")
    echo = out / "echo.flac"
    sf.write(echo, stereo, 8000, subtype="PCM_16")
    spans = []
    for (name, i, offset, part), original in zip(records, clean, strict=True):
        expected = resample_poly(part, 2, 1)
        guess = 2 * offset
        left = max(0, guess - RATE)
        segment = heard[left : guess + len(expected) + RATE].astype("float32")
        peak = int(np.argmax(correlate(segment, expected, mode="valid")))
        coefficient = float(np.corrcoef(segment[peak : peak + len(expected)], expected)[0, 1])
        if not coefficient > 0.3:
            raise RuntimeError(f"Uncertain location for {name}/{i}, correlation {coefficient}")
        spans.append(
            dict(
                scene=name,
                turn=i,
                start=left + peak,
                samples=len(expected),
                clean_samples=len(original),
                correlation=round(coefficient, 4),
                sent_start=offset,
                sent_samples=len(part),
                **echo_delay(stereo, offset, len(part)),
            )
        )
    reference = out / "original.flac"
    sf.write(reference, np.concatenate(clean), RATE, subtype="PCM_16")
    meta = dict(
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        short_buffer=short_buffer,
        echo_sha256=hashlib.sha256(echo.read_bytes()).hexdigest(),
        original_sha256=hashlib.sha256(reference.read_bytes()).hexdigest(),
        network=network,
        spans=spans,
    )
    (out / "capture.json").write_text(json.dumps(meta, indent=2) + "\n")
    print("Captured", len(spans), "questions", network, flush=True)
    print("Median echo time in ms", np.median([s["echo_ms"] for s in spans]))


def echo_delay(stereo, offset, length):
    from scipy.signal import correlate

    reference = stereo[offset : offset + length, 0].astype("float32")
    received = stereo[offset : offset + length + 8000, 1].astype("float32")
    shift = int(np.argmax(correlate(received, reference, mode="valid")))
    coefficient = float(np.corrcoef(received[shift : shift + length], reference)[0, 1])
    if not np.isfinite(coefficient) or coefficient < 0.3:
        raise ValueError("No reliable echo recorded")
    return dict(echo_ms=shift / 8, echo_correlation=round(coefficient, 4))


def words(text):
    return re.findall(r"[a-z0-9]+", text.lower().replace("'", "").replace("’", ""))


def edits(a, b):
    previous = list(range(len(b) + 1))
    for x in a:
        row = [previous[0] + 1]
        for i, y in enumerate(b):
            row.append(min(previous[i + 1] + 1, row[i] + 1, previous[i] + (x != y)))
        previous = row
    return previous[-1]


def inputs(folder, source):
    if source not in {"original", "sip"}:
        raise ValueError("Unknown source")
    path = folder / "received.flac"
    meta = json.loads((folder / "capture.json").read_text())
    if hashlib.sha256(path.read_bytes()).hexdigest() != meta["sha256"]:
        raise ValueError("Modified audio")
    heard, rate = sf.read(path, dtype="int16")
    reference = folder / "original.flac"
    if hashlib.sha256(reference.read_bytes()).hexdigest() != meta["original_sha256"]:
        raise ValueError("Modified original")
    clean, sr = sf.read(reference, dtype="int16")
    if rate != RATE or sr != RATE or heard.ndim != 1 or clean.ndim != 1:
        raise ValueError("Expected a 16 kHz mono recording")
    cursor = 0
    for t in meta["spans"]:
        material = CALLERS / t["scene"]
        query = json.loads((material / "input.json").read_text())["turns"][t["turn"] - 1]
        start = t["start"]
        if source == "sip":
            audio = heard[start - 4800 : start + t["samples"] + 11200]
        else:
            audio = np.pad(clean[cursor : cursor + t["clean_samples"]], (4800, 11200))
        cursor += t["clean_samples"]
        yield t["scene"], t["turn"], query["text"], audio


def decode(folder, recover=False):
    from pipecat.audio.vad.silero import SileroVADAnalyzer

    from workers.recognize import make_recognizer, recognize

    model = make_recognizer()
    results = []
    for source in ("original", "sip"):
        for scene, turn, expected, data in inputs(folder, source):
            for delay in (0, 8, 16, 24):
                vad = SileroVADAnalyzer()
                vad.set_sample_rate(RATE)
                audio = io.BytesIO(bytes(delay * 32) + data.tobytes() + bytes(RATE))
                events = list(recognize(audio, model, vad, None, 248, recover=recover))
                final = [text for event, text in events if event == "end" and text]
                transcript = " ".join(final)
                ref = words(expected)
                results.append(
                    dict(
                        source=source,
                        scene=scene,
                        turn=turn,
                        offset_ms=delay,
                        question=expected,
                        recognized=transcript,
                        segments=len(final),
                        edits=edits(ref, words(transcript)),
                        words=len(ref),
                        retries=sum(e == "retry" for e, t in events),
                        recovered=sum(int(t) for e, t in events if e == "retry"),
                    )
                )
        rows = [r for r in results if r["source"] == source]
        print(
            source,
            len(rows),
            "recognition passes,",
            sum(t["edits"] for t in rows),
            "edits in",
            sum(t["words"] for t in rows),
            "words",
            flush=True,
        )
    (folder / ("recovered.json" if recover else "decode.json")).write_text(
        json.dumps(results, indent=2) + "\n"
    )


def inspect_capture(folder, short_buffer):
    """Reconstruct each latency from the original outbound and returned telephone audio."""
    meta = json.loads((folder / "capture.json").read_text())
    network = meta["network"]
    if (
        not network["auth"]
        or not network["bye_ok"]
        or network["codec"] != "PCMU"
        or meta["short_buffer"] is not short_buffer
    ):
        raise ValueError("Incomplete SIP call or unexpected buffer")
    echo = folder / "echo.flac"
    if hashlib.sha256(echo.read_bytes()).hexdigest() != meta["echo_sha256"]:
        raise ValueError("Modified echo")
    data, sr = sf.read(echo, dtype="int16")
    if sr != 8000 or data.ndim != 2 or data.shape[1] != 2:
        raise ValueError("Expected stereo call at 8 kHz")
    order = [(scene, i) for scene, n in [("conversation", 8), ("transfer", 10)] for i in range(1, n + 1)]
    if [(s["scene"], s["turn"]) for s in meta["spans"]] != order:
        raise ValueError("Expected both complete conversations")
    for s in meta["spans"]:
        found = echo_delay(data, s["sent_start"], s["sent_samples"])
        if not found.items() <= s.items():
            raise ValueError("Mismatched delay")
    for source in ("sip", "original"):
        for (*_, audio), s in zip(inputs(folder, source), meta["spans"], strict=True):
            length = s["samples" if source == "sip" else "clean_samples"]
            if len(audio) != length + RATE:
                raise ValueError("Truncated question")
    return meta


def publish_echo(source, destination):
    for name in ("normal", "shorter"):
        src = source / ("echo-" + name)
        inspect_capture(src, name == "shorter")
        dest = destination / src.name
        dest.mkdir(parents=True, exist_ok=True)
        for file in ("echo.flac", "received.flac", "original.flac", "capture.json"):
            shutil.copyfile(src / file, dest / file)
        if name == "normal":
            shutil.copyfile(src / "decode.json", dest / "decode.json")
            shutil.copyfile(src / "recovered.json", dest / "recovered.json")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=["capture", "decode"])
    cli.add_argument("folder", type=Path)
    cli.add_argument("--short-buffer", action="store_true")
    cli.add_argument("--recover", action="store_true")
    args = cli.parse_args()
    if args.stage == "capture":
        asyncio.run(capture(args.folder, args.short_buffer))
    else:
        decode(args.folder, args.recover)
