"""Render the two real-time AI calls from the exported, continuous stereo recordings."""

import argparse
import json
import math
from html import escape

import numpy as np
import soundfile as sf

from bench.dialogue import RATE as PHONE
from bench.dialogue import check
from bench.export import DEST, NAMES
from bench.run import digest
from bench.scoring import speech_regions
from presentation.deck import ms, render, slide, waves
from presentation.video import FPS, RATE, encode_clip, mix, mux, stamp


def browser_trial(worker):
    folder=DEST/"on-device"
    winner=json.loads((folder/"selection.json").read_text())["selected"]
    key=f"browser-{winner}/{worker}.flac"
    path=folder/key
    calls=json.loads((folder/"measurements.json").read_text())
    call=next(c for c in calls if c["recording"]==key)
    assert digest(path)==call["sha256"]
    data,rate=sf.read(path,dtype="int16")
    assert rate==call["rate"]==48000
    regions=speech_regions(data[:,1],rate)
    turns,answers=[],[]
    for i,t in enumerate(call["turns"]):
        assert t["first"] is not None and t["first"]>t["end"]
        later=call["turns"][i+1:]
        stop=later[0]["start"] if later else len(data)
        ends=[min(b,stop) for a,b in regions if t["first"]<=a<stop]
        assert ends and t["gap_ms"]==round((t["first"]-t["end"])/48,3)
        answer=t["response"]
        if t["planned_barge_in"]:
            answer="[The caller interrupts the explanation.]"
        elif not answer:
            answer="[No complete answer recorded.]"
        reason=t["reason"] if t["rating"]!="interrupted" else "The next question cuts off this reply. It counts for timing only."
        turns.append(dict(start_frame=t["start"],end_frame=t["end"],first_frame=t["first"],
                        first_audio_ms=t["gap_ms"],reply_end_frame=ends[-1],question=t["question"],
                        aligned=t["aligned"],reason=reason,interrupted=t["planned_barge_in"]))
        answers.append(answer)
    return path,data,rate,turns,answers


def build(local=False,browser=False):
    slides, frames, captions, calls = [], [], [], []
    offset = 400 if browser else 200 if local else 100
    for i, worker in enumerate(("livekit", "pipecat"), 1):
        if browser:
            path,pcm,rate,turns,answers=browser_trial(worker)
        else:
            path = (
                DEST / "on-device/guests" / (worker + ".flac")
                if local
                else DEST / "audio" / "dialogue" / (worker + ".wav")
            )
            data = json.loads(path.with_suffix(".json").read_text())
            pcm, rate = sf.read(path, dtype="int16")
            assert (local or data["complete"]) and rate == PHONE and digest(path) == data["recording_sha256"]
            check(pcm, data)
            turns, answers = data["turns"],data["answers"]
        who = NAMES[worker]
        total = math.ceil(len(pcm) * FPS / rate)
        cuts = [0, *(round((t["start_frame"]/rate-(0.022 if prev.get("interrupted") else .3))*FPS)
                     for prev,t in zip(turns[:-1],turns[1:],strict=True)), total]
        start = sum(frames) / FPS
        for j, (t, answer) in enumerate(zip(turns, answers, strict=True)):
            a, b = cuts[j : j + 2]
            left, right = round(a * rate / FPS), round(b * rate / FPS)
            if t.get("interrupted"):
                t["reply_end_frame"]=min(right,t["reply_end_frame"])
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
            gap = t["first_audio_ms"]
            color = "green" if gap < 500 else "warn"
            display = f"{gap:g} ms" if 499 < gap < 500 else ms(gap)
            if not t.get("aligned",True):
                display,color="Uncertain","warn"
            heading=f"{who} · Travel call" if browser else f"AI caller and {who}"
            detail=t.get("reason","The caller hears the telephone audio and chooses its next question.")
            topic=("On-device &nbsp; / &nbsp; WebRTC &nbsp; / &nbsp; 48 kHz" if browser
                   else ("On-device" if local else "AI-to-AI")+" &nbsp; / &nbsp; Local SIP &nbsp; / &nbsp; 8 kHz")
            foot=("Fixed synthetic caller · Fresh model replies · Recorded at normal speed · One continuous call per framework."
                  if browser else "Both voices are synthetic. Each call plays continuously at its recorded speed. No public phone network was involved.")
            body = (
                f'<div class="between"><div><small class="green">Call {i} of 2 &nbsp; / &nbsp; Turn {j + 1} of {len(turns)}</small>'
                f'<h1>{heading}</h1></div><div><div class="big {color}">{display}</div>'
                f'<span class="tab">Response gap</span></div></div><figure>{waves(row, signals, rate)}</figure>'
                f'<div class="quote"><small class="green">Caller</small><p>“{escape(t["question"])}”</p></div>'
                f'<div class="quote"><small class="violet">{who}</small><p>“{escape(answer)}”</p></div>'
                f'<div class="trial-detail">{escape(detail)}</div>'
            )
            slide(
                slides,
                topic,
                "",
                body,
                foot,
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
    render(slides, offset=offset)
    clips = [
        encode_clip(i, n, s["wave"], 0, n / FPS)
        for i, (n, s) in enumerate(zip(frames, slides, strict=True), offset + 1)
    ]
    name="Browser-Calls" if browser else "Local-Calls" if local else "AI-Calls"
    mux(calls, clips, captions, sum(frames) / FPS, name)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    opts=cli.add_mutually_exclusive_group()
    opts.add_argument("--local", action="store_true", help="Use the on-device planetarium calls")
    opts.add_argument("--browser",action="store_true",help="Play the selected model's travel calls")
    args=cli.parse_args()
    build(args.local,args.browser)
