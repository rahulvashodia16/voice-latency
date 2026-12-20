"""Build the slides from the caller waveforms and exported trial summaries."""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
from functools import partial
from html import escape
from pathlib import Path

import numpy as np
import soundfile as sf
from playwright.sync_api import sync_playwright

from bench.export import DEST, NAMES
from bench.run import OUT
from control.rooms import LOCAL, child_env

MEDIA = LOCAL / "slides"
logo = '<svg viewBox="0 0 40 40"><rect width="40" height="40" rx="12" fill="var(--ink)"/><path d="M9 17v6m5-11v16m6-21v26m6-19v12m5-9v6" stroke="var(--bg)" stroke-width="3" stroke-linecap="round"/></svg>'


def number(v):
    return "–" if v is None else f"{math.floor(float(v) + 0.5):,}"


def ms(v):
    return number(v) + " ms" if v is not None else "–"


def table(headers, rows, compact=False):
    head = "".join(f"<th>{h}</th>" for h in headers)
    cells = "".join("<tr>" + "".join(f"<td>{v}</td>" for v in row) + "</tr>" for row in rows)
    return f'<table class="chart {"compact" if compact else ""}"><thead><tr>{head}</tr></thead><tbody>{cells}</tbody></table>'


def bar(value, maximum, worker):
    pct = 100 * (value or 0) / maximum
    return (
        f'<div style="width:228px" class="bar {worker}"><i style="width:{pct:.3f}%"></i>'
        f'<em style="left:{50000 / maximum:.2f}%"></em></div>'
    )


def latency_rows(rows, *, details=False):
    limit = max(1000, 500 * math.ceil(max(r["valid_p50"] or 0 for r in rows) / 500))
    labels = [
        "Setting",
        "First audio",
        "Valid p50",
        "Goal at 500 ms",
        "Valid p95",
        "Valid",
        "Under 500",
        "Early",
    ]
    out = []
    for r in rows:
        n = r["attempts"]
        out.append(
            [
                r["label"],
                ms(r["speech_p50"]),
                ms(r["valid_p50"]),
                bar(r["valid_p50"], limit, r["worker"]),
                ms(r["valid_p95"]),
                f"{r['valid']}/{n}",
                f"{r['passed']}/{n}",
                r["early"],
            ]
        )
    return table(labels, out, details)


def metric(title, value, detail, theme=""):
    return (
        f'<div class="metric"><small>{title}</small><div class="big {theme}">{value}</div>'
        f"<p>{detail}</p></div>"
    )


def line(title, body):
    return f'<div class="method"><h3>{title}</h3><p>{body}</p></div>'


def waves(row, pcm, sr):
    width = 1296
    length = len(pcm)
    end = int(row["input_end_frame"]) * width / length
    first = int(row["onset_frame"]) * width / length
    mark = end + sr * 0.5 * width / length
    svg = ['<svg class="wave-svg" viewBox="0 0 1296 260">']
    svg.append(
        f'<rect x="{min(first, end)}" y="27" width="{abs(first - end)}" height="200" fill="var(--tint)"/>'
    )
    for ch, y, color in [(0, 78, "var(--a)"), (1, 175, "var(--b)")]:
        bins = 648
        peaks = np.max(np.abs(pcm[: length // bins * bins, ch].reshape(bins, -1)), axis=1)
        heights = 43 * np.sqrt(peaks / max(peaks.max(), 0.02))
        segments = "".join(
            f"M{2 * i + 1} {y - a:.1f}v{2 * a:.1f}" for i, a in enumerate(heights) if a > 0.15
        )
        svg.append(
            f'<path d="M0 {y}h1296" stroke="{color}" opacity=".4"/><path d="{segments}" stroke="{color}" stroke-width="1.65"/>'
        )
    for x, y, label, color in [
        (end, 18, "CALLER ENDS", "var(--a)"),
        (mark, 247, "500 ms", "var(--hot)"),
        (first, 247, "REPLY", "var(--b)"),
    ]:
        anchor = "middle"
        if abs(mark - first) < 114 and y == 247:
            anchor = "end" if (x == min(mark, first)) else "start"
            x_text = x + (-8 if anchor == "end" else 8)
        else:
            x_text = x
        svg.append(
            f'<path d="M{x:.1f} 26V225" stroke="{color}" stroke-dasharray="5 4" stroke-width="1.5"/>'
        )
        svg.append(
            f'<text x="{x_text:.1f}" y="{y}" fill="{color}" font-size="15" text-anchor="{anchor}" font-family="Menlo,monospace">{label}</text>'
        )
    return "".join(svg) + "</svg>"


def read_exports():
    families = {v["phase"]: v["rows"] for v in json.loads((DEST / "dashboard.json").read_text())}
    with (DEST / "attempts.csv").open() as f:
        trials = {r["trial_id"]: r for r in csv.DictReader(f)}
    comparisons = json.loads((DEST / "comparisons.json").read_text())
    return families, trials, comparisons


def slide(slides, topic, title, body, foot, theme="", audio=None):
    html = (
        f'<section class="slide {theme}"><header><div class="brand">{logo}Half Second</div>'
        f'<div class="overline">{topic}</div></header><main>'
        + (f"<h1>{title}</h1>" if title else "")
        + body
        + "</main>"
        + f"<footer><span>{foot}</span><b>{len(slides) + 1:02d}</b></footer></section>"
    )
    slides.append(dict(html=html, audio=audio, topic=topic))


def make_slides():
    data, trials, comparisons = read_exports()
    slides = []

    add = partial(slide, slides)

    def replay(id, title, detail):
        r = trials[id]
        path = OUT / r["phase"] / id / "call.wav"
        if not path.exists():
            path = DEST / "audio" / (id + ".wav")
        pcm, sr = sf.read(path)
        who = NAMES[r["worker"]]
        gap = float(r["first_speech_ms"])
        style = "warn" if gap < 0 else "green"
        word = "overlap" if gap < 0 else "response gap"
        answer = escape(r["answer"])
        if id == "T020":
            answer = "“Only…” &nbsp; then &nbsp; “" + answer + "”"
        else:
            answer = f"“{answer}”"
        body = (
            f'<div class="between"><div><small class="green">{id} &nbsp; / &nbsp; {who} &nbsp; / &nbsp; {r["condition"]}</small>'
            f'<h1>{title}</h1></div><div><div class="big {style}">{ms(abs(gap))}</div>'
            f'<span class="tab">{word}</span></div></div><figure>{waves(r, pcm, sr)}</figure>'
            f'<div class="quote"><small class="green">Caller</small><p>“{escape(r["question"])}”</p></div>'
            f'<div class="quote"><small class="violet">{who}</small><p>{answer}</p></div>'
            f'<div class="trial-detail">{detail}</div>'
        )
        add(
            "Recorded trial &nbsp; / &nbsp; " + id,
            "",
            body,
            "Both channels share one clock. The recording preserves the original gap.",
            "dark audio",
            id,
        )

    held = data["confirm"]
    total = sum(r["attempts"] for r in held)
    passed = sum(r["passed"] for r in held)
    cover_metrics = "".join(
        f"<p>{NAMES[r['worker']]} &nbsp; · &nbsp; {ms(r['valid_p50'])} median</p>" for r in held
    )
    add(
        "LiveKit Agents &nbsp; / &nbsp; Pipecat",
        "",
        f"""
        <div class="cover"><div><span class="overline">Voice latency evaluation</span>
        <h1>Can we beat<br><span class="green">500 ms?</span></h1>
        <p>Timing a reply from the caller’s last sound to the first word of a useful answer.</p></div>
        <div class="score"><div class="giant">{passed}<small> / {total}</small></div>
        <h3>held-out turns met the target</h3>{cover_metrics}</div></div>""",
        "Local WebRTC on Apple silicon &nbsp; · &nbsp; Synthetic callers and narration &nbsp; · &nbsp; Real provider requests",
        "dark",
    )

    replay(
        "T071",
        "A simple closing-time question",
        "The hour is correct. The word “daily” goes beyond the facts the desk was given.",
    )
    chips = [
        ("01 / Caller", "Chromium", "48 kHz, two tracks"),
        ("02 / Speech", "Deepgram Flux", "India · 40 ms chunks"),
        ("03 / Text", "GPT-4.1 mini", "Streaming · 32 tokens"),
        ("04 / Voice", "ElevenLabs Flash", "George · 24 kHz PCM"),
        ("05 / Return", "Chromium", "First voiced word"),
    ]
    flow = '<span class="arrow">→</span>'.join(
        f'<div class="chip"><small>{n}</small><h3>{a}</h3><p>{b}</p></div>' for n, a, b in chips
    )
    add(
        "Method &nbsp; / &nbsp; One caller clock",
        "The same audio path for both agents",
        '<p class="lead">Each call joins a fresh LiveKit room with one Python worker. Both workers use the same fictional appointment desk, instructions, voice and recorded questions.</p>'
        + f'<div class="flow">{flow}</div>'
        + line(
            "Timing",
            "Record the outgoing question and decoded answer on one Web Audio timeline. Measure the gap before speaker playback.",
        )
        + line(
            "Scoring",
            "Count a turn only if the key fact is right, the agent waited, and the answer is complete. Silence, overlap and failures stay in the denominator.",
        ),
        "Calibration recovered all seven scheduled gaps, including 499, 500 and 501 ms. Exactly 500 ms fails.",
    )
    replay(
        "T038",
        "LiveKit changes its mind twice",
        "Two Wednesday drafts were cancelled. The final request began 400 ms before the recognizer committed.",
    )
    replay(
        "T037",
        "Pipecat hears the same correction",
        "One Wednesday draft was cancelled. The final request began 399 ms before the recognizer committed.",
    )

    def preparation_trace():
        parts = [
            '<svg viewBox="0 0 1296 154" style="display:block;margin-top:22px;font-size:19px" fill="var(--ink)">',
            '<text x="200" y="22" text-anchor="middle">Model request</text>',
            '<text x="440" y="22" text-anchor="middle">Turn confirmed</text>',
            '<path d="M440 34v118" stroke="var(--hot)" stroke-width="2" stroke-dasharray="5 4"/>',
        ]
        for trial, y in (("T038", 63), ("T037", 121)):
            row = trials[trial]
            start = float(row["request_vs_end_ms"])
            text = start + float(row["model_ms"])
            pcm = float(row["turn_to_audio_ms"])
            voice = pcm - float(row["synthesis_ms"])
            assert start < 0 < text <= voice < pcm
            parts.append(f'<text x="0" y="{y + 6}">{NAMES[row["worker"]]}</text>')
            for lo, hi, color in ((start, text, "a"), (text, voice, "rule"), (voice, pcm, "b")):
                parts.append(
                    f'<rect x="{440 + lo * 0.6}" y="{y - 10}" width="{(hi - lo) * 0.6}" height="20" fill="var(--{color})"/>'
                )
            parts.append(f'<text x="{458 + pcm * 0.6}" y="{y + 6}">PCM at +{ms(pcm)}</text>')
        return "".join(parts) + "</svg>"

    def correction(id):
        r = trials[id]
        return [
            NAMES[r["worker"]],
            r["requests"],
            r["cancellations"],
            ms(r["request_vs_end_ms"]),
            ms(r["model_ms"]),
            ms(r["synthesis_ms"]),
            ms(r["first_speech_ms"]),
        ]

    add(
        "Trace &nbsp; / &nbsp; T038 and T037",
        "Both models started 400 ms early",
        '<p class="lead">Both requests still needed over 900 ms to produce the first text.</p>'
        + table(
            [
                "Worker",
                "Requests",
                "Cancelled",
                "Start vs final",
                "First text",
                "First PCM",
                "Caller gap",
            ],
            [correction("T038"), correction("T037")],
        )
        + preparation_trace()
        + '<p class="note"><b class="green">Green</b> runs from request to first text. Gray shows text buffering. <b class="violet">Purple</b> runs from synthesis input to first uncompressed audio. The caller gap is measured separately from the recorded conversation.</p>',
        "Both agents dropped their Wednesday drafts. Pipecat reports text as its pipeline releases it.",
    )

    replay(
        "T020",
        "Ending a turn too early",
        "At the 0.50 end threshold, Pipecat started speaking during the correction. The final answer alone would hide the cutoff.",
    )
    screen = data["screen"]
    add(
        "Development &nbsp; / &nbsp; 120 attempts",
        "Speed and interruptions",
        latency_rows(screen, details=True),
        "First audio is the median across timed replies. Bars show valid p50. Eager changes preparation. End changes final confidence.",
    )

    rt = data["realtime_control"]
    add(
        "Control &nbsp; / &nbsp; 36 attempts",
        "High eagerness was not the fastest",
        '<p class="lead">The native OpenAI Realtime model received the same 12 prompts at each setting. The service confirmed all 36 settings. This model produces speech directly.</p>'
        + latency_rows(rt)
        + '<div class="callout"><p>High eagerness cut into one correction. Low and medium had nearly identical medians. The sample is too small to rank their long delays reliably.</p></div>',
        "LiveKit Realtime adapter &nbsp; · &nbsp; gpt-realtime-mini &nbsp; · &nbsp; Marin voice &nbsp; · &nbsp; Semantic turn detection",
        "dark",
    )
    delta = comparisons["held_out"]
    ci = delta["bootstrap_95_ms"]
    interval = f"{number(ci[0])} to {ms(ci[1])}" if ci else "pending"
    add(
        "Confirmation &nbsp; / &nbsp; Paired test",
        "What happened on new questions",
        '<p class="lead">The settings were frozen before testing. LiveKit used 0.40 for preparation and Pipecat used 0.60. Both kept final confidence at 0.70.</p>'
        + latency_rows(held)
        + '<div class="metrics">'
        + metric("Paired median", ms(delta["median_ms"]), "Pipecat minus LiveKit", "green")
        + metric("95% interval", interval, "Resampled by session block")
        + metric("Matched pairs", str(delta["pairs"]), "Valid answers on both sides")
        + "</div>",
        "24 new questions repeated in five blocks. Medians and p95 use valid answers. Pass rates use all attempts.",
    )
    rows = []
    for r in held:
        rows.append(
            [
                NAMES[r["worker"]],
                ms(r["decision_p50"]),
                ms(r["model_p50"]),
                ms(r["tts_p50"]),
                r["proposed_turns"],
                r["cancelled_turns"],
                f"${r['estimated_per_valid_usd']:.4f}",
            ]
        )
    add(
        "Engineering &nbsp; / &nbsp; Stage timing",
        "The model consumed the largest share",
        '<p class="lead">Model time is measured from the request to the first exposed text. The network and provider queue are part of this number.</p>'
        + table(
            ["Worker", "Turn decision¹", "Model", "Synthesis", "Proposals²", "Cancels²", "Per valid³"],
            rows,
        )
        + '<div class="callout"><p>Streaming helps once a response begins. To hide the first model round trip, start preparing an answer while the caller is still speaking.</p></div>'
        + '<p class="note">¹ Last loud worker sample to the provider’s final decision. &nbsp; ² Turns with at least one event. &nbsp; ³ Estimated from observed usage at published unit rates, excluding unreported work.</p>',
        "Stage medians describe separate events. They cannot be added to reconstruct the caller’s wait.",
    )
    if "preempt" in data:
        add(
            "Extra experiment &nbsp; / &nbsp; LiveKit",
            "How much does early synthesis save?",
            '<p class="lead">These paired trials held early preparation at 0.40 and final confidence at 0.70. The second setting allowed the voice to be prepared before the turn was final.</p>'
            + latency_rows(data["preempt"])
            + '<div class="callout"><p>Early synthesis only helps if there is enough time between a usable prediction and the final turn decision. Discarded drafts can cost extra.</p></div>',
            "Exploratory run on development audio. The original settings and held-out results stay fixed.",
        )
    if "predict" in data:
        add(
            "Extra experiment &nbsp; / &nbsp; Read-only requests",
            "Use the rest of the question to prepare",
            '<p class="lead">A narrow rule recognizes an office-hours question in a partial transcript. The model generates a fresh answer. A changed or unknown request discards the draft.</p>'
            + latency_rows(data["predict"], details=True)
            + '<p class="note">Eight hours questions, two revisions and two other requests per row. The controls normalize the same questions and wait until the final transcript. The mixed test above stays separate.</p>',
            "Synthetic longer questions &nbsp; · &nbsp; No saved responses &nbsp; · &nbsp; No actions executed while the user speaks",
            "dark",
        )
        if "X024" in trials and trials["X024"]["passed"] == "True":
            draft = trials["X024"]
            replay(
                "X024",
                "A draft that beat the clock",
                f"The model began {ms(-float(draft['request_vs_end_ms']))} before the final signal. Playback waited for confirmation. This is one successful example.",
            )
    if "endpoint" in data:
        add(
            "Extra experiment &nbsp; / &nbsp; Turn confirmation",
            "Ask the recognizer to finish sooner",
            '<p class="lead">With a stable office-hours question and a pause, the agent can request a final transcript. It still checks the answer against that transcript before speaking.</p>'
            + latency_rows(data["endpoint"], details=True)
            + '<p class="note">The pause rule also lets uncertain partial words settle. These paired results measure both changes together. A pause in the middle of a question can still cause a cutoff.</p>',
            "Q027 spans 492–516 ms across detection thresholds. Excluding this unclear case leaves LiveKit's first setting at 2/12 passes.",
        )
    if "validation" in data:
        add(
            "Extra experiment &nbsp; / &nbsp; New questions",
            "Does the improvement carry over?",
            '<p class="lead">Each worker took 12 new calls with the pause rule. Eight asked about hours, two changed direction and two required the regular pipeline.</p>'
            + latency_rows(data["validation"])
            + '<div class="callout"><p>All nine passes were hours questions. In V007, LiveKit spoke 137 ms early. On the same question, Pipecat answered twice. Both mistakes count as failures.</p></div>',
            "A narrow follow-up on synthetic English questions. These trials stay separate from the original 240.",
            "dark",
        )
    if "phone" in data:
        if trials.get("G003", {}).get("route") == "sip" and trials["G003"]["valid"] == "True":
            replay(
                "G003",
                "A call through the local SIP bridge",
                f"The caller negotiated 8 kHz PCMU. Setup took {ms(trials['G003']['setup_ms'])} before the question. No carrier was involved.",
            )
        add(
            "Telephony &nbsp; / &nbsp; Number-free test",
            "What the local phone path adds",
            latency_rows(data["phone"], details=True)
            + '<p class="note">All routes run on the same Mac. The delayed path adds 50 ms each way, ±8 ms jitter and 1% silence replacement. No mobile network or physical handset was measured.</p>',
            "PCMU at 8 kHz in 20 ms packets. SIP uses an authenticated local trunk. Call setup is reported separately.",
        )
    if "barge_livekit" in comparisons:
        bars = [comparisons["barge_" + k] for k in ("livekit", "pipecat")]
        table_data = [
            [
                n,
                ms(r["delay_p50"]),
                ms(r["stop_p50"]),
                f"{r['recovered']}/{r['attempts']}",
                ms(r["recovery_p50"]),
            ]
            for n, r in zip(["LiveKit", "Pipecat"], bars, strict=True)
        ]
        add(
            "Interruption &nbsp; / &nbsp; Ten deliberate overlaps",
            "Can the caller interrupt the answer?",
            '<p class="lead">The first question asks when the desk closes. About 300 ms into the reply, the caller asks when it opens. A recovery must answer nine and return audible speech.</p>'
            + table(["Worker", "Interrupt at", "Old speech stops", "Recovered", "New reply"], table_data)
            + '<div class="callout"><p>Pipecat cut off its first reply in all five calls. LiveKit finished speaking over the caller in all five. Both recovered the new opening-time question.</p></div>',
            "Median stop time starts at interruption onset. New reply time starts at its end. These trials are separate from normal turns.",
        )
    add(
        "Recommendation &nbsp; / &nbsp; Appointment desk",
        "What I would keep",
        '<p class="lead">Start with LiveKit B2 for the next mixed-question pilot. It had zero early replies in 120 held-out turns. The paired results leave the overall speed ranking uncertain.</p>'
        + '<div style="margin-top:40px">'
        + line(
            "Keep the guard",
            "Let the model prepare text early. Wait for the confirmed request and check the facts before releasing speech or taking action.",
        )
        + line(
            "Limit prediction",
            "Test the faster draft only for read-only office hours. Keep corrections, short replies and bookings on the ordinary path.",
        )
        + line(
            "Test next",
            "Reduce the wait for the first model token. Then repeat with spontaneous callers, a real handset and a carrier route.",
        )
        + "</div>",
        "Evidence includes the trial recordings, caller timestamps, worker events, costs and a full offline rescore.",
        "mint",
    )
    if "mixed" in data:
        original = len(slides)
        followup(add, data, comparisons)
        for s in slides[original:]:
            s["appendix"] = True
    return slides


def followup(add, data, comparisons):
    add(
        "Follow-up &nbsp; / &nbsp; Text generation",
        "How soon could the model start?",
        '<p class="lead">Six settings, twelve prompts. Every setting ran first twice.</p>'
        + '<div class="metrics">'
        + metric("GPT-4.1 mini", "792 ms", "Short prompt, standard processing")
        + metric("GPT-4.1 mini", "540 ms", "Same prompt, priority processing", "green")
        + metric("GPT-5.4 nano", "610 ms", "One missed clarification", "violet")
        + "</div>"
        + line(
            "Answer quality",
            "Both GPT-4.1 mini settings passed all 12 content and extra-claim checks.",
        )
        + line(
            "Larger replay",
            "With 24 mixed prompts and five-word replies, priority took 618 ms versus 656 ms on automatic processing.",
        ),
        "First text is measured from the chat request. It excludes speech recognition, synthesis and telephone transport.",
        "dark",
    )
    rows = []
    for phase in ("confirm", "mixed"):
        for r in data[phase]:
            rows.append(
                [
                    NAMES[r["worker"]],
                    r["setting"],
                    ms(r["model_p50"]),
                    ms(r["valid_p50"]),
                    ms(r["valid_p95"]),
                    f"{r['valid']}/{r['attempts']}",
                    r["early"],
                    r["passed"],
                ]
            )
    add(
        "Follow-up &nbsp; / &nbsp; Mixed questions",
        "Does faster text reach the caller?",
        '<p class="lead">H5 starts a short draft on sentence punctuation and discards it if the words change. Each agent heard the same 24 questions again with priority processing.</p>'
        + table(
            ["Agent", "Mode", "Text p50", "Valid p50", "Valid p95", "Valid", "Early", "Under 500"], rows
        )
        + '<p class="note">An earlier draft can overlap recognition. A correction can also throw that work away. A slower model request on H035 took over nine seconds.</p>',
        "The first run had five blocks. H5 was a later exploratory run. Provider conditions and settings both changed.",
    )
    if "sip_fast" in data:
        add(
            "Follow-up &nbsp; / &nbsp; Local SIP",
            "The fast path over the phone",
            '<p class="lead">Twelve longer questions per agent. Eight ask about hours, two change direction and two need the ordinary response path.</p>'
            + latency_rows(
                [
                    dict(r, label=NAMES[r["worker"]] + " · " + name)
                    for phase, name in [("validation", "WebRTC"), ("sip_fast", "SIP")]
                    for r in data[phase]
                ]
            )
            + '<p class="note">Both SIP agents spoke too soon when the caller switched from closing to opening. Both also lost the meaning of a question when recognition split off its last word.</p>',
            "Same recordings and G settings across routes. The runs took place at different times. SIP used an authenticated local connection.",
        )
    if "sip_priority" in data and "sip_mixed" in data:
        add(
            "Follow-up &nbsp; / &nbsp; Priority processing on SIP",
            "Shorter replies on two workloads",
            '<p class="lead">G5 repeats the twelve longer questions with the original pause check and a shorter prompt. H5 handles one example from each of the six mixed categories.</p>'
            + latency_rows(
                [
                    dict(r, label=NAMES[r["worker"]] + " · " + r["setting"])
                    for key in ("sip_priority", "sip_mixed")
                    for r in data[key]
                ]
            )
            + '<p class="note">G5 changed the number of sub-500 ms calls from three to four on LiveKit and from three to one on Pipecat. All twelve H5 calls returned valid replies, but none met the target.</p>',
            "Both tests used live synthesis and fresh language model responses over a local SIP connection.",
        )
    if "sip_eagerness" in data:
        pair = comparisons["sip_audio_high_low"]
        add(
            "Follow-up &nbsp; / &nbsp; Semantic eagerness",
            "High eagerness did not always win",
            '<p class="lead">The Realtime voice agent heard the same questions over SIP at three eagerness levels. The server acknowledged the requested value on every call.</p>'
            + latency_rows(data["sip_eagerness"])
            + '<div class="callout"><p>Within matched questions, high started '
            + ms(abs(pair["median_ms"]))
            + " sooner than low at the median. The direction changed across batches. Medium returned 24 valid replies in 24 calls.</p></div>",
            "24 matched sets · Four blocks · The resampled range for high minus low runs from −231 to +175 ms.",
        )
    calls = [
        d
        for section in json.loads((DEST / "dashboard.json").read_text())
        for d in section.get("dialogues", [])
    ]
    if calls:
        rows = [
            [NAMES[c["worker"]], f"{c['seconds']} s", *[ms(t["gap"]) for t in c["turns"]]] for c in calls
        ]
        add(
            "Follow-up &nbsp; / &nbsp; AI-to-AI calls",
            "The caller heard the answer",
            '<p class="lead">A separate AI spoke to each agent over one continuous SIP call. It received only telephone audio from the agent and chose its own follow-ups.</p>'
            + table(["Desk", "Duration", "First reply", "Second reply", "Third reply"], rows)
            + '<div style="margin-top:36px">'
            + line(
                "Conversation",
                "The caller asked about Friday on one call and Monday on the other. Both agents offered Thursday at three. The caller then asked whether that was the earliest option.",
            )
            + line(
                "Replay",
                "Open AI-Calls.mp4 or choose AI caller on SIP under Recordings in Listen.html. Gaps run from the end of the caller’s speech to the first sound of the reply.",
            )
            + "</div>",
            "Two synthetic conversations · No microphone, handset or carrier · Separate from the repeatable benchmark.",
            "mint",
        )
    path = DEST / "live-demo/calls.json"
    if path.is_file():
        rows = []
        for call in json.loads(path.read_text()):
            gaps = [t["gap"] for t in call["turns"]]
            rows.append(
                [
                    NAMES[call["worker"]],
                    f"{call['seconds']:.1f} s",
                    ms(min(gaps)),
                    ms(np.median(gaps)),
                    ms(max(gaps)),
                    f"{sum(g < 500 for g in gaps)}/{len(gaps)}",
                ]
            )
        add(
            "Live demo &nbsp; / &nbsp; Browser audio",
            "Eight turns in one call",
            '<p class="lead">Each agent heard the same synthetic caller through the microphone input. The caller followed a script. The agents generated their replies live.</p>'
            + table(["Agent", "Duration", "Fastest", "Median", "Slowest", "Under 500 ms"], rows)
            + '<div style="margin-top:32px">'
            + line(
                "Interrupt",
                "The caller switched from Kyoto to Rome, interrupted a rainbow explanation and asked for twelve times eight. Both agents answered ninety-six and remembered Rome.",
            )
            + line(
                "Replay",
                "Open Recordings in Listen.html and play from turn 6. Neither agent reached the half-second goal on these questions.",
            )
            + "</div>",
            "Two WebRTC calls · Deepgram Flux, GPT-5.4 nano and ElevenLabs Flash · No carrier or physical microphone.",
        )


def render(slides, *, offset=0, pdf=None):
    media = MEDIA / pdf.stem if pdf else MEDIA
    media.mkdir(exist_ok=True, parents=True)
    css = Path(__file__).with_name("theme.css").read_text()
    body = "".join(s["html"] for s in slides)
    page_html = f'<!doctype html><html lang="en"><meta charset="utf-8"><title>Half Second · Voice latency</title><style>{css}</style><body>{body}</body></html>'
    (media / ("calls.html" if offset else "deck.html")).write_text(page_html)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True, executable_path=os.getenv("CHROMIUM_PATH"), env=child_env()
        )
        page = browser.new_page(viewport=dict(width=1440, height=810), device_scale_factor=4 / 3)
        page.set_content(page_html)
        issues = page.evaluate("""()=>Array.from(document.querySelectorAll('section')).map((el,i)=>{
            const main=el.querySelector('main').getBoundingClientRect()
            const foot=el.querySelector('footer').getBoundingClientRect()
            return [i+1,Math.round(foot.top-main.bottom),el.scrollWidth-el.clientWidth]
        }).filter(r=>r[1]<6 || r[2]>0)""")
        if issues:
            raise ValueError(f"Slide overflow (page, space, overflow) {issues}")
        if not offset:
            page.pdf(
                path=str(pdf or DEST / "Findings.pdf"), prefer_css_page_size=True, print_background=True
            )
        for i, frame in enumerate(page.locator(".slide").all()):
            if slides[i]["audio"]:
                slides[i]["wave"] = frame.evaluate("""el=>{
                    const a=el.getBoundingClientRect(), b=el.querySelector('svg.wave-svg').getBoundingClientRect()
                    return [b.x-a.x,b.y-a.y,b.width,b.height].map(x=>Math.round(x*4/3))
                }""")
            frame.screenshot(path=str(media / f"{i + offset + 1:02}.png"))
        browser.close()
    if offset:
        return
    save = [
        dict(page=i + 1, topic=s["topic"], audio=s["audio"], wave=s.get("wave"))
        for i, s in enumerate(slides)
        if not s.get("appendix")
    ]
    (media / "sequence.json").write_text(json.dumps(save, indent=2))
    print("Rendered", len(slides), "slides.")


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    render(make_slides())
