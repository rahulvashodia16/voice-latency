"""Render the on-device walkthrough with local narration and unshortened response gaps."""

import hashlib
import json
import math
import subprocess

import numpy as np
import soundfile as sf

from bench.device_results import DEST
from bench.scoring import speech_regions
from control.rooms import ROOT, child_env
from presentation.deck import MEDIA
from presentation.on_device import read
from presentation.video import FPS, RATE, captions, encode_clip, mix, mux, stamp

SCRIPTS = [
    [
        "Can a voice agent answer a brand new question in half a second?",
        "We tested LiveKit and Pipecat on one Mac. We counted two things.",
        "How quickly did a voice come back? And did the answer actually help?",
    ],
    [
        "Both agents listen to the caller's voice. The caller can also give them background notes.",
        "A small language model writes a draft as the voice trails off. The speech engine can prepare the first phrase in private.",
        "If the caller continues, the agent can discard the draft. This saves time without needing an answer library.",
    ],
    [
        "Here is the first turn of a browser call. The green waveform is the caller. Purple is the answer.",
    ],
    [
        "On this trip planning exercise, all sixteen responses with the smaller base model started within half a second. No cloud response did.",
        "Four replies mixed up travel currency with a workshop fee. The caller also interrupted two explanations.",
        "That left ten useful replies that started in time.",
    ],
    [
        "First, we trained the model on individual questions. Then we tried conversations with corrections and topic changes.",
        "That second approach raised the number of useful replies in time from twenty two to twenty eight, out of thirty six.",
        "It also had one early interruption. Under our original rule that kept the base model as the default.",
    ],
    [
        "Next, we sent the same questions through a local telephone bridge.",
        "With the fixed medium pause, zero out of sixteen starts beat the target. With balanced pauses, thirteen did.",
        "That setting also starts work earlier. A smaller mixer buffer saved about twenty five milliseconds on an echo test. A carrier could add more delay.",
    ],
    [
        "Listen to the caller change their mind. Then hear the agent channel on its own. There is a false start before the final answer.",
    ],
    [
        "We also played thirty one public recordings to each agent. Every recording started a new call with no background notes.",
        "With balanced pauses, the original model started fifty three of sixty two replies in time. Just fourteen were also useful.",
        "One fast answer invented a bus route before asking where the caller was.",
    ],
    [
        "For your own test, enter a few new facts, ask a follow up, then interrupt an explanation.",
        "Half a second is possible. The hardest part is knowing when a caller has really finished and answering the right question.",
    ],
]


def signature(sentence):
    return hashlib.sha256(sentence.encode()).hexdigest()[:24]


def narrated(folder):
    index = folder / "voiceover.json"
    index.write_text(json.dumps({signature(s): s for page in SCRIPTS for s in page}, indent=2) + "\n")
    subprocess.run(
        [ROOT / "workers/pipecat/.venv/bin/python", "-m", "presentation.voiceover", index],
        env=child_env(),
        cwd=ROOT,
        check=True,
    )


def excerpt(recording, index):
    record = next(c for c in read("measurements.json") if c["recording"] == recording)
    path = DEST / recording
    if hashlib.sha256(path.read_bytes()).hexdigest() != record["sha256"]:
        raise ValueError("Unexpected recording")
    pcm, sr = sf.read(path)
    turns = record["turns"]
    t = turns[index]
    a = max(0, t["start"] - round(0.2 * sr))
    b = turns[index + 1]["start"] - round(0.25 * sr) if index + 1 < len(turns) else len(pcm)
    assert t["aligned"] and sr == RATE
    return pcm[a:b], t, a


def show():
    folder = MEDIA / "On-device"
    slides = json.loads((folder / "sequence.json").read_text())
    assert len(slides) == len(SCRIPTS)
    narrated(folder)
    audio, subs, parts = [], [], []
    total = 0
    for slide, paragraph in zip(slides, SCRIPTS, strict=True):
        n = slide["page"]
        chunks = [np.zeros(round(0.4 * RATE))]

        def now(chunks=chunks, total=total):
            return (total + sum(len(c) for c in chunks)) / RATE

        for sentence in paragraph:
            voice = mix(folder / (signature(sentence) + ".wav"))
            subs.extend(captions(sentence, now(), len(voice) / RATE))
            chunks.extend([voice, np.zeros(round(0.29 * RATE))])
        wave, begin, duration = slide.get("wave"), 0.0, 0.0
        if n == 3:
            x, t, a = excerpt("browser-balanced/livekit.flac", 0)
            begin = now() - total / RATE
            duration = len(x) / RATE
            end = speech_regions(x[:, 1], RATE)[-1][1]
            for first, last, who, text in [
                (t["start"] - a, t["end"] - a, "Caller", t["question"]),
                (t["first"] - a, end, "LiveKit", t["response"]),
            ]:
                subs.append(
                    f"{stamp(now() + first / RATE)} --> {stamp(now() + last / RATE)}\n{who} · {text}"
                )
            chunks.append(x.sum(axis=1))
        if n == 7:
            x, t, a = excerpt("pause-medium/pipecat.flac", 2)
            for isolated in (False, True):
                if isolated:
                    chunks.append(np.zeros(RATE // 3))
                base = now()
                speech = speech_regions(x[:, 1], RATE)
                assert len(speech) >= 2 and speech[0][1] < t["end"] - a
                first = (
                    "Pipecat · [False start]"
                    if isolated
                    else "Caller · " + t["question"] + "\n[Pipecat starts speaking during the pause]"
                )
                left, right = speech[0] if isolated else (t["start"] - a, t["end"] - a)
                subs.append(f"{stamp(base + left / RATE)} --> {stamp(base + right / RATE)}\n{first}")
                onset = next(i for i, j in speech if i > t["end"] - a)
                subs.append(
                    f"{stamp(base + onset / RATE)} --> {stamp(base + speech[-1][1] / RATE)}\nPipecat · "
                    + t["response"]
                )
                chunks.append(x[:, 1] if isolated else x.sum(axis=1))
        chunks.append(np.zeros(RATE // 2))
        track = np.concatenate(chunks)
        frames = math.ceil(len(track) * FPS / RATE)
        length = frames * (RATE // FPS)
        audio.append(np.pad(track / max(1, np.max(np.abs(track)) / 0.93), (0, length - len(track))))
        total += length
        parts.append(encode_clip(300 + n, frames, wave, begin, duration, image=folder / f"{n:02}.png"))
    mux(audio, parts, subs, total / RATE, "Walkthrough")


if __name__ == "__main__":
    show()
