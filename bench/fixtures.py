"""Make the fixed caller corpus with the system synthesizer on macOS."""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "bench/fixtures"
RATE = 48000
VOICES = ("Rishi", "Samantha", "Daniel", "Aman", "Samantha", "Rishi")
OFFER = "Would you like the available appointment on Thursday at three?"
# First two inputs in each group are for development. The rest are held out.
LINES = {
    "simple": [
        ("What time do you close?", "five"),
        ("When do you open?", "nine"),
        ("What's your closing time?", "five"),
        ("What time does the office open?", "nine"),
        ("Can you tell me when you close?", "five"),
        ("When do you start in the morning?", "nine"),
    ],
    "short": [
        ("Yes.", "confirm"),
        ("Yes please.", "confirm"),
        ("Sure.", "confirm"),
        ("That works.", "confirm"),
        ("Okay.", "confirm"),
        ("Yes, that works.", "confirm"),
    ],
    "pause": [
        ("Can I come on|Thursday at three?", "slot"),
        ("Is there an appointment|on Thursday at three?", "slot"),
        ("Can you fit me in|on Thursday at three?", "slot"),
        ("Could I have|the Thursday three PM slot?", "slot"),
        ("Is there anything free|on Thursday at three?", "slot"),
        ("How about|three PM on Thursday?", "slot"),
    ],
    "correction": [
        ("Can I come on Tuesday?|Sorry, Thursday at three.", "slot"),
        ("Book it for Wednesday.|Actually, Thursday at three.", "slot"),
        ("Friday please.|No, Thursday at three please.", "slot"),
        ("On Tuesday at five.|Sorry, make that Thursday at three.", "slot"),
        ("Could I do Monday?|I mean Thursday at three.", "slot"),
        ("I'd like Wednesday.|Sorry, Thursday at three instead.", "slot"),
    ],
    "unclear": [
        ("Can I come then?", "clarify"),
        ("Will that time work?", "clarify"),
        ("Can you do that day?", "clarify"),
        ("Could I come at that time?", "clarify"),
        ("Does that work for you?", "clarify"),
        ("Can I have that one?", "clarify"),
    ],
    "noise": [
        ("What time do you open?", "nine"),
        ("What time do you close?", "five"),
        ("What are your opening hours?", "hours"),
        ("When does the office close?", "five"),
        ("At what time do you open?", "nine"),
        ("When do you close the office?", "five"),
    ],
}


def voiced_bounds(samples, sr=RATE, *, floor=0.0018):
    # Reference marks come from clean speech, before adding background noise.
    block = sr // 1000
    rms = np.sqrt(np.mean(samples[: len(samples) // block * block].reshape(-1, block) ** 2, axis=1))
    mask = np.convolve((rms > floor).astype(int), np.ones(6), mode="same") >= 3
    indices = np.flatnonzero(mask)
    if not len(indices):
        raise ValueError("silent fixture")
    return int(indices[0] * block), int((indices[-1] + 1) * block)


def speak(text, voice, speed):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "speech.aiff"
        subprocess.run(["say", "-v", voice, "-r", str(speed), "-o", str(out), text], check=True)
        x, rate = sf.read(out)
    g = math.gcd(rate, RATE)
    audio = resample_poly(x, RATE // g, rate // g)
    start, end = voiced_bounds(audio)
    return audio[start:end]


def main():
    FIXTURES.mkdir(exist_ok=True)
    rng = np.random.default_rng(20261217)
    index = {}
    for group, examples in LINES.items():
        for i, (utterance, goal) in enumerate(examples):
            name = f"{'dev' if i < 2 else 'test'}-{group}-{i + 1 if i < 2 else i - 1:02}"
            voice = VOICES[i]
            speed = [165, 174, 168, 156, 192, 180][i]
            parts = [speak(part, voice, speed) for part in utterance.split("|")]
            gap = [600, 900, 300, 600, 900, 300][i] if len(parts) > 1 else 0
            sound = parts[0]
            if gap:
                sound = np.concatenate([sound, np.zeros(gap * 48), parts[1]])
            sound = sound * (0.81 / np.max(abs(sound)))
            speech = np.pad(sound, (RATE // 5, RATE // 4))
            start, end = voiced_bounds(speech)
            if group == "noise":
                speech += rng.normal(0, 0.0035, len(speech))
            path = FIXTURES / f"{name}.wav"
            sf.write(path, speech, RATE, subtype="PCM_16")
            index[name] = dict(
                voice=voice,
                source="macOS say",
                speed=speed,
                text=utterance.replace("|", " "),
                goal=goal,
                rate=RATE,
                start=start,
                end=end,
                gap_ms=gap,
                gap_start=RATE // 5 + len(parts[0]) if gap else None,
                history=OFFER if group == "short" else "",
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            )
            print(name, voice, round((end - start) / RATE, 2), flush=True)
    (FIXTURES / "index.json").write_text(json.dumps(index, indent=2) + "\n")


if __name__ == "__main__":
    main()
