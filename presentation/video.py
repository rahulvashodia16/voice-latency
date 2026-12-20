"""Narrate slide stills and replay recorded calls at their original speed."""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import math
import os
import re
import secrets
import subprocess
from pathlib import Path

import aiohttp
import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from bench.export import DEST
from bench.run import OUT
from bench.scoring import speech_regions
from control.budget import Budget
from control.rooms import LOCAL
from presentation.deck import MEDIA

RATE = 48000
FPS = 24
NARRATOR = "EXAVITQu4vr4xnSDxMaL"
NARRATION = LOCAL / "narration"
MODEL = "eleven_flash_v2_5"


def render_cache(text):
    key = hashlib.sha256((MODEL + NARRATOR + text).encode()).hexdigest()[:20]
    return NARRATION / (key + ".wav")


async def record(scripts):
    NARRATION.mkdir(parents=True, exist_ok=True)
    key = os.environ["ELEVENLABS_API_KEY"]
    budget = Budget(LOCAL / "spending.sqlite")
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=35)) as session:
            for text in scripts:
                path = render_cache(text)
                if not text or path.exists():
                    continue
                if len(text) > 360:
                    raise ValueError("Split the narration at a natural pause")
                budget.reserve("voice-over-" + secrets.token_hex(8), "narration")
                async with session.post(
                    "https://api.elevenlabs.io/v1/text-to-speech/" + NARRATOR,
                    headers={"xi-api-key": key},
                    params={"output_format": "pcm_24000"},
                    json=dict(text=text, model_id=MODEL),
                ) as res:
                    if res.status != 200:
                        raise RuntimeError(f"Narration request returned HTTP {res.status}")
                    raw = await res.read()
                    x = np.frombuffer(raw, "<i2")
                    if len(x) < 2400 or np.max(abs(x)) < 700:
                        raise ValueError("Invalid narration")
                    sf.write(path, x, 24000)
                    print("Recorded", round(len(x) / 24000, 2), "seconds", flush=True)
    finally:
        budget.close()


def mix(path):
    audio, sr = sf.read(path, always_2d=True)
    signal = audio.sum(axis=1)
    if sr != RATE:
        signal = resample_poly(signal, RATE, sr)
    return signal * (0.89 / max(abs(signal).max(), 0.01))


def stamp(t):
    total = round(1000 * t)
    minutes, r = divmod(total, 60000)
    return f"{minutes // 60:02}:{minutes % 60:02}:{r // 1000:02},{r % 1000:03}"


def captions(text, start, length):
    parts = [s for s in re.split(r"(?<=[.?!]) +", text) if s]
    sentences = []
    for s in parts:
        chunk = ""
        for word in s.split():
            if len(chunk) + len(word) > 77:
                sentences.append(chunk.strip())
                chunk = ""
            chunk += word + " "
        sentences.append(chunk.strip())
    total = sum(len(s) for s in sentences)
    for s in sentences:
        duration = len(s) * length / total
        yield f"{stamp(start)} --> {stamp(start + duration)}\n{s}"
        start += duration


def dialogue(row, path, start):
    pcm, rate = sf.read(path)
    user = speech_regions(pcm[:, 0], rate)
    reply = speech_regions(pcm[:, 1], rate)
    end = int(row["input_end_frame"])
    assert user and reply and reply[0][0] == int(row["onset_frame"])
    lines = [f"Caller  ·  {row['question']}"]
    if reply[0][0] < end:
        lines.append("[Agent starts to speak during the correction]")
    yield f"{stamp(start + user[0][0] / rate)} --> {stamp(start + end / rate)}\n" + "\n".join(lines)
    first = next(a for a, _ in reply if a >= end)
    yield f"{stamp(start + first / rate)} --> {stamp(start + reply[-1][1] / rate)}\nAgent  ·  {row['answer']}"


def encode_clip(num, frames, wave, begin, duration, *, image=None):
    source = image or MEDIA / f"{num:02}.png"
    target = MEDIA / f"part-{num:02}.mp4"
    cmd = [
        "ffmpeg",
        "-loglevel",
        "error",
        "-y",
        "-threads",
        "1",
        "-framerate",
        str(FPS),
        "-loop",
        "1",
        "-i",
        str(source),
    ]
    if wave:
        x, y, w, h = wave
        line = f"color=c=white:s=4x{h // 2 * 2}:r={FPS}[cursor]"
        effect = (
            f"[0:v][cursor]overlay=x='{x}+{w}*(t-{begin})/{duration}':y={y}"
            f":enable='between(t,{begin},{begin + duration})':format=auto"
        )
        cmd += ["-filter_complex_threads", "1", "-filter_complex", line + ";" + effect]
    cmd += [
        "-frames:v",
        str(frames),
        "-an",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-preset",
        "veryfast",
        "-tune",
        "stillimage",
        "-crf",
        "17",
        "-pix_fmt",
        "yuv420p",
        str(target),
    ]
    subprocess.run(cmd, check=True)
    return target.name


def play(scripts, sequence, preview=False):
    with (DEST / "attempts.csv").open() as f:
        trials = {r["trial_id"]: r for r in csv.DictReader(f)}
    voices = []
    videos = []
    subtitles = []
    elapsed = 0
    for slide, text in zip(sequence, scripts, strict=True):
        num = slide["page"]
        samples = [np.zeros(round(RATE * 0.22))]
        if text:
            narration = mix(render_cache(text))
            subtitles.extend(captions(text, elapsed + 0.22, len(narration) / RATE))
            samples.append(narration)
        begin = sum(map(len, samples)) / RATE
        duration = 0
        if slide["audio"]:
            name = slide["audio"]
            path = OUT / trials[name]["phase"] / name / "call.wav"
            if not path.exists():
                path = DEST / "audio" / (name + ".wav")
            subtitles.extend(dialogue(trials[name], path, elapsed + begin))
            audio = mix(path)
            duration = len(audio) / RATE
            samples.append(audio)
        samples.append(np.zeros(round(RATE * 0.48)))
        size = RATE // FPS
        total = sum(map(len, samples))
        frames = math.ceil(total / size)
        voices.append(np.pad(np.concatenate(samples), (0, frames * size - total)))
        print(num, round(elapsed, 2), round(frames / FPS, 2), flush=True)
        videos.append(encode_clip(num, frames, slide["wave"], begin, duration))
        elapsed += frames / FPS
    mux(voices, videos, subtitles, elapsed, "Demo", preview)


def mux(voices, videos, subtitles, elapsed, name, preview=False):
    sf.write(MEDIA / "mix.wav", np.concatenate(voices), RATE)
    (MEDIA / "list.txt").write_text("".join(f"file '{v}'\n" for v in videos))
    if subtitles:
        subs = "\n\n".join(f"{i + 1}\n{item}" for i, item in enumerate(subtitles))
        (MEDIA / "notes.srt").write_text(subs + "\n")
        if not preview:
            (DEST / (name + ".srt")).write_text(subs + "\n")
    target = MEDIA / "preview.mp4" if preview else DEST / (name + ".mp4")
    cmd = [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        "list.txt",
        "-i",
        "mix.wav",
    ]
    if subtitles:
        cmd += ["-i", "notes.srt", "-c:s", "mov_text", "-metadata:s:s:0", "language=eng"]
    cmd += [
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "144k",
        "-movflags",
        "+faststart",
        "-metadata",
        "title=Half Second | Voice agent evaluation",
        "-metadata",
        "comment=Synthetic voices. Recorded agent responses at original speed.",
        str(target),
    ]
    subprocess.run(cmd, cwd=MEDIA, check=True)
    check = json.loads(
        subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(target)])
    )
    sizes = {s["codec_type"]: float(s["duration"]) for s in check["streams"]}
    assert max(abs(sizes[k] - elapsed) for k in ("video", "audio")) < 0.08
    print(target.name, sizes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--paid", action="store_true", help="Synthesize missing narrator segments with ElevenLabs."
    )
    parser.add_argument(
        "--preview", action="store_true", help="Check an original call and moving playhead offline."
    )
    args = parser.parse_args()
    shots = json.loads((MEDIA / "sequence.json").read_text())
    if args.preview:
        play([""], [shots[1]], preview=True)
    else:
        script = json.loads(Path(__file__).with_name("narration.json").read_text())
        if len(script) != len(shots):
            parser.error("One script entry per slide is required.")
        if args.paid:
            asyncio.run(record(script))
        if any(line and not render_cache(line).exists() for line in script):
            parser.error("Narrator audio is local. Use --paid to regenerate it.")
        play(script, shots)
