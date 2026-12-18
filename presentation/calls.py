"""Render the two real-time AI calls from the exported, continuous stereo recordings."""

import json
import math
from html import escape

import numpy as np
import soundfile as sf

from bench.dialogue import RATE as PHONE
from bench.dialogue import check
from bench.export import DEST, NAMES
from bench.run import digest
from presentation.deck import ms, render, slide, waves
from presentation.video import FPS, RATE, encode_clip, mix, mux, stamp


def build():
    slides, frames, captions, calls = [], [], [], []
    for i, worker in enumerate(("livekit", "pipecat"), 1):
        path = DEST / "audio" / "dialogue" / (worker + ".wav")
        data = json.loads(path.with_suffix(".json").read_text())
        pcm, rate = sf.read(path, dtype="int16")
        assert data["complete"] and rate == PHONE and digest(path) == data["recording_sha256"]
        check(pcm, data)
        turns = data["turns"]
        who = NAMES[worker]
        total = math.ceil(len(pcm) * FPS / rate)
        cuts = [0, *(round((t["start_frame"] / rate - 0.3) * FPS) for t in turns[1:]), total]
        start = sum(frames) / FPS
        for j, (t, answer) in enumerate(zip(turns, data["answers"], strict=True)):
            a, b = cuts[j : j + 2]
            left, right = round(a * rate / FPS), round(b * rate / FPS)
            assert (
                left
                <= t["start_frame"]
                < t["end_frame"]
                < t["first_frame"]
                < t["reply_end_frame"]
                <= right
            )
            signals = pcm[left:right].astype(float) / 32768
            row = dict(input_end_frame=t["end_frame"] - left, onset_frame=t["first_frame"] - left)
            body = (
                f'<div class="between"><div><small class="green">Call {i} of 2 &nbsp; / &nbsp; Turn {j + 1} of 3</small>'
                f'<h1>AI caller and {who}</h1></div><div><div class="big green">{ms(t["first_audio_ms"])}</div>'
                f'<span class="tab">Response gap</span></div></div><figure>{waves(row, signals, rate)}</figure>'
                f'<div class="quote"><small class="green">Caller</small><p>“{escape(t["question"])}”</p></div>'
                f'<div class="quote"><small class="violet">{who}</small><p>“{escape(answer)}”</p></div>'
                '<div class="trial-detail">The caller hears the telephone audio and chooses its next question.</div>'
            )
            slide(
                slides,
                "AI-to-AI &nbsp; / &nbsp; Local SIP &nbsp; / &nbsp; 8 kHz",
                "",
                body,
                "Both voices are synthetic. Each call plays continuously at its recorded speed. No public phone network was involved.",
                "dark audio",
                worker,
            )
            frames.append(b - a)
            for first, last, label, text in [
                (t["start_frame"], t["end_frame"], "Caller", t["question"]),
                (t["first_frame"], t["reply_end_frame"], who, answer),
            ]:
                captions.append(
                    f"{stamp(start + first / rate)} --> {stamp(start + last / rate)}\n{label}  ·  {text}"
                )
        # Only video cuts change at turn boundaries. Keep the entire audio track intact.
        signal = mix(path)
        calls.append(np.pad(signal, (0, total * (RATE // FPS) - len(signal))))
    render(slides, offset=100)
    clips = [
        encode_clip(i, n, s["wave"], 0, n / FPS)
        for i, (n, s) in enumerate(zip(frames, slides, strict=True), 101)
    ]
    mux(calls, clips, captions, sum(frames) / FPS, "AI-Calls")


if __name__ == "__main__":
    build()
