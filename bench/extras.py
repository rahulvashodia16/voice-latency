"""Separate, never-used-for-selection inputs for interruptions and early synthesis."""

from __future__ import annotations

import argparse
import json

import numpy as np
import soundfile as sf

from bench.fixtures import FIXTURES, RATE, VOICES, speak, voiced_bounds
from bench.run import digest

QUESTIONS = [
    ("What time do you open if I want to visit the office in person?", "nine"),
    ("When do you close the front desk for visitors in the evening?", "five"),
    ("What are your opening hours for people who want to come to the office?", "hours"),
    ("When do you open the office for appointments in the morning?", "nine"),
    ("What time do you close if I want to stop by after work today?", "five"),
    ("What are your office hours if I want to come in without an appointment?", "hours"),
    ("What time do you open the front desk for visitors in the morning?", "nine"),
    ("When do you close if I want to pick up my paperwork in person?", "five"),
    ("What time do you close, sorry I meant when do you open?", "nine"),
    ("What time do you open, actually I need to know when you close.", "five"),
    ("What time do you have available for an appointment on Thursday at three?", "slot"),
    ("When do you have time to see me on Thursday at three?", "slot"),
]
INTERRUPT = "Sorry, what time do you open?"


FRESH = [
    ("When does your office open for people with an appointment?", "nine"),
    ("What time do you close if I need to pick up my paperwork?", "five"),
    ("What are your usual office hours for visitors?", "hours"),
    ("What time does the front desk open if I come by in person?", "nine"),
    ("When do you close the office if I want to visit today?", "five"),
    ("What are your regular business hours for appointments?", "hours"),
    ("When do you open for people who need information?", "nine"),
    ("What time does your office close for appointments today?", "five"),
    ("What time do you open, no, I meant what time do you close?", "five"),
    ("When do you close the office, sorry, when do you open?", "nine"),
    ("Can I have an appointment on Thursday at three in the afternoon?", "slot"),
    ("Can we do that one instead?", "clarify"),
]


def main(fresh=False):
    index = FIXTURES / "extra.json"
    info = json.loads(index.read_text()) if fresh else {}
    corpus = FRESH if fresh else [(INTERRUPT, "nine"), *QUESTIONS]
    for i, (text, goal) in enumerate(corpus, start=int(fresh)):
        name = f"fresh-{i:02}" if fresh else f"extra-{i:02}" if i else "interrupt"
        voice = VOICES[i % 4]
        speed = [165, 174, 168, 156][i % 4]
        sound = speak(text, voice, speed)
        sound = sound * (0.81 / np.max(abs(sound)))
        audio = np.pad(sound, (RATE // 5 if i else 0, RATE // 4))
        start, end = voiced_bounds(audio)
        path = FIXTURES / (name + ".wav")
        sf.write(path, audio, RATE, subtype="PCM_16")
        info[name] = dict(
            voice=voice,
            source="macOS say",
            speed=speed,
            text=text,
            goal=goal,
            rate=RATE,
            start=start,
            end=end,
            gap_ms=0,
            gap_start=None,
            history="",
            sha256=digest(path),
        )
    index.write_text(json.dumps(info, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--fresh", action="store_true")
    main(cli.parse_args().fresh)
