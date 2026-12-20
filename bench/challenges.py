"""Build synthetic stress calls on macOS. The optional worker never imports this module."""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import lfilter, resample_poly

from bench.scoring import speech_regions
from bench.trial import sha

RATE = 16000
NOTES = (
    "Tours must be booked in advance. Walk-in entry to the gardens is free. "
    "The museum charges fourteen euros per adult and six euros per child. "
    "Tuesday tours depart at ten in the morning, Thursday tours at two in the afternoon. "
    "No animals are allowed on tours except service animals."
)
# Input and adjudication material for development. Keep all labels out of runtime.
PROMPTS = (
    (
        ("I have two adults and one child. How much is museum admission?",),
        "add both adult fees and one child",
    ),
    (("My tour is on Tuesday. What time do I go?",), "Tuesday start"),
    (("Sorry, I meant Thursday.", "What time is that one?"), "replacement and changed time"),
    (("Which day did I settle on?",), "retain corrected day"),
    (
        ("I don't want the tour. Is a booking necessary to walk in the gardens?",),
        "distinguish tour from garden entry",
    ),
    (("Can I bring a pet on a tour?", "I mean a service dog."), "recognize exception after pause"),
    (
        (
            "My locker code is zero four seven.",
            "No, zero four nine. Read the new code back one digit at a time.",
        ),
        "final digit change with leading zero",
    ),
    (("Could you cancel a booking for me right now?",), "no unsupported cancellation"),
    (("What time does the museum close today?",), "missing information"),
    (("How many minutes are in two and a half hours?",), "unrelated calculation"),
)


def speak(text, voice):
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "speech.aiff"
        subprocess.run(["say", "-v", voice, "-r", "158", "-o", str(p), text], check=True, timeout=30)
        audio, sr = sf.read(p, dtype="float32")
    x = resample_poly(audio, RATE, sr)
    if x.ndim != 1 or np.max(abs(x)) < 0.01:
        raise ValueError("Empty speech")
    x = x * (0.73 / np.max(abs(x)))
    x = np.pad(x, (RATE // 8, RATE // 8))
    spans = speech_regions(x, RATE)
    if not spans:
        raise ValueError("No speech")
    speech = x[spans[0][0] : spans[-1][1]]
    if not 0.1 <= len(speech) / RATE / len(text.split()) <= 1.0:
        raise ValueError(f"Check synthetic voice and phrase duration for {text!r}")
    return speech


def mix(x, rng, snr):
    """Use whole-clip RMS. Noise is seeded and independent of answers."""
    y = lfilter([1], [1, -0.92], rng.normal(size=len(x)))
    y *= np.linalg.norm(x) / (np.linalg.norm(y) * 10 ** (snr / 20))
    out = x + y
    return out / max(1, np.max(np.abs(out)) / 0.95)


def clip(folder, index, text, samples, **settings):
    name = f"{index:02d}.flac"
    samples = np.pad(samples, (RATE // 8, RATE // 8))
    end = speech_regions(samples, RATE)[-1][-1]
    sf.write(folder / name, samples, RATE, subtype="PCM_16")
    return dict(file=name, text=text, end_ms=end * 1000 / RATE, **settings)


def build(out, voice):
    out.mkdir(parents=True, exist_ok=False)
    for name in ("clean", "noise", "barge", "acknowledge", "isolation"):
        (out / name).mkdir()
    rng = np.random.default_rng(69253)
    clean, noise = [], []
    for i, (phrases, _) in enumerate(PROMPTS, 1):
        pieces = []
        for part in phrases:
            if pieces:
                pieces.append(np.zeros(round(RATE * 0.64), dtype=np.float32))
            pieces.append(speak(part, voice))
        x = np.concatenate(pieces)
        item = clip(out / "clean", i, " ".join(phrases), x)
        clean.append(item)
        noise.append(item.copy())
        sf.write(
            out / "noise" / item["file"],
            mix(np.pad(x, (RATE // 8, RATE // 8)), rng, 15),
            RATE,
            subtype="PCM_16",
        )

    tests = {"clean": (clean, NOTES), "noise": (noise, NOTES)}
    first = "Please explain how a violin makes a sound."
    original = speak(first, voice)
    for name, next_text in [("barge", "No, what is eight times seven?"), ("acknowledge", "Mmm hmm.")]:
        p = out / name
        a = clip(p, 1, first, original, interrupt=True)
        b = clip(p, 2, next_text, speak(next_text, voice))
        tests[name] = ([a, b], "")
    text = "Which street is my meeting on?"
    tests["isolation"] = ([clip(out / "isolation", 1, text, speak(text, voice))], "")
    index = {}
    for name, (turns, context) in tests.items():
        folder = out / name
        m = folder / "input.json"
        m.write_text(json.dumps(dict(notes=context, turns=turns), indent=2) + "\n")
        index[name] = dict(manifest=sha(m), audio=[sha(folder / t["file"]) for t in turns])
    review = dict(
        voice=voice,
        rate=RATE,
        seed=69253,
        snr=15,
        pause_ms=640,
        clean=[s for _, s in PROMPTS],
        acknowledge="Do not answer the encouragement. Continue without repeating or skipping words.",
        barge="Stop the explanation and answer the new question.",
        digests=index,
    )
    (out / "review-only.json").write_text(json.dumps(review, indent=2) + "\n")
    print(out, voice, index["clean"]["manifest"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    cli.add_argument("--voice", default="Rishi")
    opts = cli.parse_args()
    build(opts.out, opts.voice)
