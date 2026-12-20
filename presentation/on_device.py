"""Regenerate the follow-up deck directly from the released lossless-call measurements."""

import csv
import json
from functools import partial
from html import escape
from statistics import median

import soundfile as sf

from bench.device_results import DEST, WORKERS, decision, summarize
from presentation.deck import bar, line, metric, ms, render, slide, table, waves


def read(file):
    return json.loads((DEST / file).read_text())


def count(rows):
    return f"{sum(t['useful_under_500'] for t in rows)} / {len(rows)}"


def outcome(rows):
    stats = summarize(rows)
    return f"{stats['under_500']} / {len(rows)}"


def stats_by(rows, worker):
    return summarize([r for r in rows if r["worker"] == worker])


def note(s):
    return f'<p class="note">{s}</p>'


def make_slides():
    calls = read("measurements.json")
    result = decision(calls)
    assert result == read("selection.json")
    which = result["selected"]
    name = "multi-turn adapter" if which == "context" else "original 2B weights"
    slides = []
    add = partial(slide, slides)

    def turns(*groups, worker=None):
        rows = [
            t
            for c in calls
            for t in c["turns"]
            if t["group"] in groups and (worker is None or t["worker"] == worker)
        ]
        assert rows
        return rows

    balanced = turns("browser-balanced")
    travel = turns("browser-" + which)
    phone = turns("phone-" + which)
    replay = turns("replay-balanced")
    title = (
        '<div class="cover"><div><span class="tag overline">LiveKit &nbsp; + &nbsp; Pipecat</span>'
        "<h1>Can it reply<br>in 500 ms?</h1>"
        "<p>We moved listening, language and speech onto one Mac. Both agents can start an answer in time. "
        "What they say still matters.</p></div>"
        f'<div class="score"><div class="giant green">{outcome(replay)}</div>'
        "<h3>replies started in time on the public question replay</h3>"
        f'<div class="big violet">{count(replay)}</div>'
        "<p>also passed the content review.<br>31 questions × 2 frameworks, one new call each.</p></div></div>"
    )
    add(
        "Voice latency &nbsp; / &nbsp; On-device results",
        "",
        title,
        "Apple M4 · 16 GB · English · WebRTC · Every attempt counts. The threshold excludes 500 ms exactly.",
        "dark",
    )

    with (DEST / "model-screen/turns.csv").open() as f:
        screen = [r for r in csv.DictReader(f) if r["prompt"] == "0"]

    def phrase(model):
        return ms(median(float(r["phrase_ms"]) for r in screen if r["model"] == model))

    steps = [
        ("01 · Listen", "Parakeet + Silero", "16 kHz microphone audio"),
        ("02 · Draft", "Qwen 3.5 2B", "Private streamed reply"),
        ("03 · Speak", "Phonon", "Prepare a first phrase"),
        ("04 · Confirm", "Release or discard", "Hold until turn end"),
    ]
    boxes = '<div class="arrow">→</div>'.join(
        f'<div class="chip"><small>{a}</small><h3>{b}</h3><p>{c}</p></div>' for a, b, c in steps
    )
    add(
        "How it works",
        "Start work while the caller pauses",
        '<p class="lead">A pause lets the agent draft a reply. '
        'The agent waits for confirmation before speaking.</p><div class="flow">'
        + boxes
        + "</div>"
        + line(
            "LiveKit Agents",
            "A provisional transcript starts generation and speech synthesis inside AgentSession.",
        )
        + line(
            "Pipecat",
            "Pipecat reuses a prepared phrase when the confirmed words match the draft.",
        )
        + line(
            "Choosing a model",
            f"Median time to a first phrase across 32 requests was {phrase('2B')} for 2B and {phrase('4B')} for 4B.",
        ),
        "The agents receive audio, optional notes and conversation history. No lookup table, prerecorded opener or answer key.",
    )

    sample = next(c for c in calls if c["recording"] == "browser-balanced/livekit.flac")
    t = sample["turns"][0]
    assert t["aligned"] and t["useful_under_500"]
    pcm, rate = sf.read(DEST / sample["recording"])
    start = max(0, t["start"] - int(0.2 * rate))
    stop = sample["turns"][1]["start"] - int(0.25 * rate)
    wave = waves(
        dict(input_end_frame=t["end"] - start, onset_frame=t["first"] - start), pcm[start:stop], rate
    )
    body = (
        '<div class="between"><div><small class="green">LiveKit &nbsp; / &nbsp; Recorded browser call</small>'
        "<h1>What the caller hears</h1></div>"
        f'<div><div class="big green">{ms(t["gap_ms"])}</div><span class="tab">First audio</span></div></div>'
        f"<figure>{wave}</figure>"
        f'<div class="quote"><small class="green">Caller</small><p>{escape(t["question"])}</p></div>'
        f'<div class="quote"><small class="violet">Agent</small><p>{escape(t["response"])}</p></div>'
        '<div class="trial-detail">The two channels share a 48 kHz clock. The shaded gap includes the audio round trip and all remaining model work.</div>'
    )
    add(
        "Measurement &nbsp; / &nbsp; One example",
        "",
        body,
        "Original 2B model · Balanced pauses · Travel, turn 1 · Room setup and model loading finish before the caller speaks.",
        "dark audio",
        "livekit",
    )

    baseline = read("../live-demo/calls.json")
    data = []
    for worker, label in WORKERS.items():
        earlier = next(c for c in baseline if c["worker"] == worker)
        times = [t["gap"] for t in earlier["turns"]]
        data.append(
            [
                label + " · Cloud",
                ms(median(times)),
                bar(median(times), 1800, worker),
                f"{sum(0 <= x < 500 for x in times)} / {len(times)}",
                "—",
            ]
        )
        for variant, title in [
            ("balanced", "Mac 2B"),
            ("large", "Mac 4B"),
            ("context", "Mac 2B + training"),
        ]:
            rows = turns("browser-" + variant, worker=worker)
            mid = summarize(rows)["median_ms"]
            data.append(
                [label + " · " + title, ms(mid), bar(mid, 1800, worker), outcome(rows), count(rows)]
            )
    add(
        "Same questions &nbsp; / &nbsp; Browser",
        "Eight turns with a change of plans", 
        table(["Conversation", "Median gap", "500 ms target", "In time", "Useful in time"], data, True)
        + note(
            f"With the original 2B weights, {outcome(balanced)} starts met the target. Only {count(balanced)} also passed content review. The agent mixed up travel money and a workshop fee."
        ),
        "Synthetic speech · Same travel questions · The deliberate interruption counts for onset only. The earlier cloud calls used a separate review.",
    )

    rows = []
    for g, title in [
        ("transfer-base", "Original weights"),
        ("transfer-prompt", "Spoken guidance"),
        ("transfer-adapter", "Single-turn training"),
        ("transfer-balanced", "Guidance + balanced pauses"),
        ("transfer-context", "Multi-turn training + balanced pauses"),
    ]:
        items = turns(g)
        stats = summarize(items)
        rows.append(
            [title, ms(stats["median_ms"]), stats["early"], stats["split"], outcome(items), count(items)]
        )
    scores = result["scores"]
    add(
        "Fine-tuning &nbsp; / &nbsp; Repair café",
        "Did training improve the replies?",
        table(
            ["Two ten-turn calls", "Median", "Early", "Split", "In time", "Useful in time"], rows, True
        )
        + note(
            f"Selection used both the travel and café calls. Under balanced pauses, spoken guidance scored {scores['balanced']['useful_under_500']}/36 useful replies in time. The second adapter scored {scores['context']['useful_under_500']}/36. We kept the {name}."
        )
        + note(
            "An adapter could win only by improving the count without increasing early replies. We set that rule before training."
        ),
        "First three rows use fixed medium pauses. Each adapter used separate authored examples. Checkpoints were selected by validation loss.",
    )

    rows = []
    for setting, title in [
        ("high", "High · 176 ms"),
        ("medium", "Medium · 248 ms"),
        ("low", "Low · 640 ms"),
        ("adaptive", "Adaptive · 176 / 560 ms"),
        ("balanced", "Balanced · 248 / 560 ms"),
        ("context", "Balanced + training"),
        ("shorter", "Balanced + smaller buffer"),
    ]:
        items = turns("phone-" + setting)
        stats = summarize(items)
        rows.append(
            [
                title,
                *(ms(stats_by(items, w)["median_ms"]) for w in WORKERS),
                stats["split"],
                outcome(items),
                count(items),
            ]
        )
    echo = [
        ms(median(r["echo_ms"] for r in read("echo-" + folder + "/capture.json")["spans"]))
        for folder in ("normal", "shorter")
    ]
    add(
        "Telephony &nbsp; / &nbsp; Local SIP",
        "The phone connection takes time too",
        table(
            ["Pause after speech", "LiveKit", "Pipecat", "Split", "In time", "Useful in time"],
            rows,
            True,
        )
        + note(
            f"A smaller mixer buffer cut median echo time from {echo[0]} to {echo[1]} across 18 clips."
        )
        + note(
            "Balanced pauses also change when drafting starts. Compare fixed settings to isolate the wait."
        ),
        "Two eight-turn calls per row · Median gaps · Authenticated SIP and 8 kHz PCMU on one Mac · No carrier, handset or public telephone network.",
        "dark",
    )

    rows = []
    for setting, title in [
        ("adaptive", "Adaptive fast"),
        ("balanced", "Adaptive balanced"),
        ("medium", "Fixed medium"),
        ("low", "Fixed low"),
    ]:
        items = turns("pause-" + setting)
        s = summarize(items)
        rows.append(
            [
                title,
                *(ms(stats_by(items, w)["median_ms"]) for w in WORKERS),
                s["early"],
                s["split"],
                outcome(items),
                count(items),
            ]
        )
    add(
        "Interruptions &nbsp; / &nbsp; Stress test",
        "A pause can sound like the end",
        '<p class="lead">The synthetic caller paused for 380 to 520 ms inside three questions. Each framework heard the same audio on WebRTC.</p>'
        + table(
            ["Setting", "LiveKit", "Pipecat", "Early", "Split", "In time", "Useful in time"], rows, True
        )
        + note(
            "An early start talks over the caller. A split means more than one final transcript. A fast answer to only half a question earns no credit."
        ),
        "Median signed gaps include overlaps. For callers who often hesitate, try Low and expect a longer wait.",
    )

    rows = []
    for g, title in [("independent", "First run"), ("replay-balanced", "Balanced replay"), ("replay-context", "Fine-tuned replay")]:
        for worker, label in WORKERS.items():
            items = turns(g, worker=worker)
            stats = summarize(items)
            rows.append(
                [
                    label + " · " + title,
                    ms(stats["median_ms"]),
                    ms(stats["p95_ms"]),
                    stats["uncertain"],
                    outcome(items),
                    count(items),
                ]
            )
    add(
        "Public recordings &nbsp; / &nbsp; No notes",
        "What happens on new voices?",
        table(
            ["31 questions each", "Median", "p95", "Uncertain", "In time", "Useful in time"], rows, True
        )
        + note(
            f"On a separate ten-turn parcel conversation, both frameworks together scored {count(turns('parcel-base'))} useful replies in time with the original weights and {count(turns('parcel-context'))} with the conversation adapter."
        )
        + note(
            "The replay uses the same public questions as the first run. Neither these questions nor the parcel call selected the adapter. Content ratings are AI judgments."
        ),
        "Public speech from Pipecat AI STT benchmark data · CC BY 4.0 · Full attribution in bench/callers/README.md · One fresh room per clip.",
    )

    add(
        "Takeaways &nbsp; / &nbsp; Live demo",
        "What to try in the room",
        '<div class="metrics">'
        + metric("Selected · travel", count(travel), "useful and in time on WebRTC", "green")
        + metric("Selected · same trip", count(phone), "useful and in time on local SIP", "violet")
        + metric("Selected · public", count(replay), "useful and in time on WebRTC", "green")
        + "</div>"
        + line(
            "Change the facts",
            "Enter your own background in the notes field. Ask about it, switch topics, then correct yourself.",
        )
        + line(
            "Check the timing",
            "Interrupt an explanation. Listen for stale replies. Compare Low and Balanced using the same words.",
        )
        + line(
            "Where it breaks",
            "Speech recognition can change a name. Small models can invent details. Half a second is achievable on some turns and remains unreliable across questions.",
        ),
        "Choose Live demo after starting the local app. Listen.html includes both the successes and failures offline.",
        "dark",
    )
    return slides


if __name__ == "__main__":
    render(make_slides(), pdf=DEST.parent / "On-device.pdf")
