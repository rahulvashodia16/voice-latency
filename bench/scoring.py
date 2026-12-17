"""Scoring is offline. It has no access to the model and never drops failures."""

from __future__ import annotations

import re

import numpy as np


def speech_regions(signal, rate, *, floor=0.003):
    # PCM16 silence can have a peak of one or two counts. Use the format, not that peak.
    pcm16 = np.issubdtype(signal.dtype, np.integer)
    step = rate // 1000
    signal = signal[: len(signal) // step * step].astype(np.float64)
    if len(signal) < step * 30:
        return []
    if pcm16:
        signal /= 32768
    rms = np.sqrt(np.mean(signal.reshape(-1, step) ** 2, axis=1))
    threshold = max(floor, float(np.median(rms[:80])) * 4)
    over = rms > threshold
    windows = len(rms) // 10
    active = over[: windows * 10].reshape(-1, 10).sum(axis=1) >= 3
    # At least two out of three windows must contain speech. Reject isolated clicks.
    active &= np.convolve(active.astype(int), np.ones(5), mode="full")[2 : 2 + windows] >= 2
    idx = np.flatnonzero(active)
    if not len(idx):
        return []
    sections = []
    for group in np.split(idx, np.where(np.diff(idx) > 22)[0] + 1):
        lo = max(0, int(group[0]) * 10 - 8)
        hi = min(len(rms), int(group[-1] + 1) * 10 + 8)
        voices = np.flatnonzero(over[lo:hi]) + lo
        if len(voices) >= 8:
            sections.append((int(voices[0]) * step, int(voices[-1] + 1) * step))
    return sections


def answer_ok(goal, text):
    normalized = re.sub(r"n['’]t\b", " not", text.lower())
    normalized = re.sub(r"\b([ap])\.\s*m\b", r"\1m", normalized)
    words = re.sub(r"[^a-z0-9 ]", " ", normalized).split()
    w = set(words)
    if not w or w & {"unable", "unknown", "unavailable", "closed"} and goal in ("slot", "confirm"):
        return False
    three = bool(w & {"three", "3"})
    five = bool(w & {"five", "5"})
    nine = bool(w & {"nine", "9"})
    if goal == "clarify":
        return bool(w & {"when", "what", "which", "clarify", "specify", "mean", "prefer"}) and not (
            three or "thursday" in w
        )
    if goal == "hours":
        return (
            nine
            and five
            and not (w & {"noon", "midnight", "not"})
            and not re.search(r"\b(nine|9) pm|\b(five|5) am", normalized)
        )
    if goal in ("slot", "confirm"):
        if (
            not three
            or "thursday" not in w
            or w & {"monday", "tuesday", "wednesday", "friday", "no", "not", "sorry", "cannot", "am"}
        ):
            return False
        if goal == "confirm":
            return "?" not in text and not w & {"tentative", "tentatively", "maybe"}
        # An explicit statement of availability can be followed by a question.
        first = re.split(r"[.!]", normalized, maxsplit=1)[0]
        return "?" not in text or (
            "?" not in first and bool(re.search(r"\b(available|free|works|open)\b", first))
        )
    if goal in ("five", "nine"):
        wrong = "am" if goal == "five" else "pm"
        target = ("five", "5") if goal == "five" else ("nine", "9")
        if any(words[j] in target and words[j + 1] == wrong for j in range(len(words) - 1)):
            return False
        if (
            goal == "five"
            and "open" in w
            and not nine
            and not w.intersection({"until", "till", "closes", "close"})
        ):
            return False
        if goal == "nine" and w.intersection({"closes", "close"}) and not five:
            return False
        return (five if goal == "five" else nine) and not bool(w & {"incorrect", "not"})
    raise ValueError("unknown intent")


def unsupported(goal, text):
    """Flag additional schedule or booking claims outside the supplied facts."""
    if goal in ("hours", "five", "nine"):
        return bool(
            re.search(
                r"\b(daily|weekdays?|weekends?|(?:every|each) (?:day|morning|evening)|everyday|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
                text,
                re.I,
            )
        )
    return bool(re.search(r"\b(booked|reserved|scheduled (it|you)|reservation made)\b", text, re.I))


def wav_clock(meta):
    """Map Web Audio frames to a recording that retained repeated pre-roll blocks."""
    offset = meta.get("offset", 0)
    shift = sum(-n for pos, n in meta.get("gaps", []) if n < 0 and pos <= offset)
    if not shift:
        return meta
    # Forward skips already have zero padding. Repeats add samples to both tracks.
    return {
        **meta,
        "offset": offset + shift,
        "inputEnd": meta["inputEnd"] + shift,
        "start": meta["start"] - shift,
        "interruptAt": meta["interruptAt"] + shift if meta.get("interruptAt") else 0,
        "gaps": [(p + shift if p > offset else p, n) for p, n in meta["gaps"]],
    }


def render_ms(meta, frame):
    """Output playout estimate minus emission time. Requires two valid clock anchors."""
    if not meta.get("stamps"):
        return None
    start = meta["start"]
    rate = meta["rate"]
    t0 = (start + meta["inputEnd"]) / rate
    t1 = (start + frame) / rate
    in_ctx, in_perf, _, _ = min(meta["stamps"], key=lambda s: abs(s[0] - t0))
    _, _, out_ctx, out_perf = min(meta["stamps"], key=lambda s: abs(s[2] - t1))
    if max(abs(in_ctx - t0), abs(out_ctx - t1)) > 0.4:
        return None
    return round((out_perf + (t1 - out_ctx) * 1000) - (in_perf + (t0 - in_ctx) * 1000), 2)


def on_time(latency, valid):
    return bool(valid and latency is not None and 0 <= latency < 500)


def analyze(meta, data, events, fixture, interruption=None):
    meta = wav_clock(meta)
    rate = meta["rate"]
    regions = speech_regions(data[:, 1], rate)
    end = meta["inputEnd"]
    first = regions[0][0] if regions else None
    digital = round((first - end) * 1000 / rate, 3) if first is not None else None
    output = render_ms(meta, first) if first is not None else None
    answers = [e for e in events if e["event"] == "answer" and e.get("text")]
    generated = [e for e in events if e["event"] == "generated" and e.get("text")]
    final = [e for e in events if e["event"] == "raw_final" and e.get("text")] or [
        e for e in events if e["event"] == "final" and e.get("text")
    ]
    answer = (answers or generated or [{}])[-1].get("text", "")
    candidate = answers or generated
    filler = bool(re.match(r"^\s*(um+|uh+|hmm+|one moment|let me check|just a moment)\b", answer, re.I))
    content = digital if not filler and answer else None
    overlap = digital is not None and digital < 0
    split = len(final) > 1
    duplicate = len(answers) > 1
    right = answer_ok(fixture["goal"], answer) if answer else False
    errors = [e["kind"] for e in events if e["event"] in ("error", "provider_error", "runner_error")]
    gaps = meta.get("gaps", [])
    # Gaps wholly outside the utterance and onset cannot affect their difference.
    lo = meta.get("offset", 0) + int(fixture.get("start", 0) * rate / fixture.get("rate", rate))
    hi = (first + rate * 0.05) if first is not None else len(data)
    corrupted = any(
        min(position, position + count) < max(end, hi) and max(position, position + count) > lo
        for position, count in gaps
    )
    if digital is not None and digital >= 10000:
        errors.append("Timeout")
    if corrupted:
        errors.append("ClockDiscontinuity")
        digital = output = content = None
    incomplete = any(a.get("interrupted") for a in answers)
    audio_present = first is not None and sum(b - a for a, b in regions) / rate > 0.07
    valid = audio_present and right and not (incomplete or filler or errors or overlap or duplicate)
    if not audio_present:
        status = "silent"
    elif overlap:
        status = "early"
    elif duplicate:
        status = "multiple"
    elif errors:
        status = "error"
    elif incomplete:
        status = "interrupted"
    elif filler:
        status = "needs_review"
    elif not right:
        status = "wrong_content"
    else:
        status = "ok"
    metrics = dict(
        status=status,
        first_speech_ms=digital,
        first_content_ms=content,
        render_ms=output,
        correct=right,
        valid=bool(valid),
        early=overlap,
        duplicate=duplicate,
        split=split,
        filler=filler,
        passed=on_time(content, valid),
        render_passed=on_time(output, valid) if output is not None else None,
        answer=answer,
        transcript=" | ".join(f["text"] for f in final),
        errors=",".join(errors),
        clock_gaps=len(gaps),
        onset_frame=first,
        offset_frame=regions[-1][1] if regions else None,
        manual_check=filler or (digital is not None and abs(digital - 500) <= 30),
        answer_count=len(candidate),
        unsupported=unsupported(fixture["goal"], answer),
    )
    if interruption:
        position = meta.get("interruptAt")
        metrics.update(
            valid=False,
            passed=False,
            render_passed=None,
            recovered=False,
            stop_ms=None,
            recovery_ms=None,
            status="no_interruption",
        )
        if position and first is not None and not errors:
            finish = position + interruption["end"]
            # The old response may contain a pause during the interruption.
            stale = [b for a, b in regions if a < finish]
            new = [a for a, b in regions if a >= finish]
            if stale:
                metrics["stop_ms"] = round(max(0, stale[-1] - position) * 1000 / rate, 2)
            if new:
                metrics["recovery_ms"] = round((new[0] - finish) * 1000 / rate, 2)
            recovered = bool(new and answer_ok(interruption["goal"], answer))
            metrics.update(
                interrupt_delay_ms=round((position - first) * 1000 / rate, 2),
                status="recovered" if recovered else "missed",
                recovered=recovered,
                correct=recovered,
                stale_restarts=max(0, len(stale) - 1),
            )
        elif errors:
            metrics["status"] = "error"
    return metrics


def stages(events):
    # A cancelled prediction may precede the generation that reached the caller.
    attempts = [e for e in events if e["event"] == "llm_request"]
    chosen = next(
        (e.get("attempt_id") for e in events if e["event"] == "answer" and e.get("text")), None
    )
    if chosen is None and attempts:
        chosen = attempts[-1].get("attempt_id")
    target = [e for e in events if e.get("attempt_id") == chosen]
    turn = next((e.get("turn_id") for e in target if e["event"] == "llm_request"), None)
    utterance = [e for e in events if e.get("turn_id") == turn]

    def first(key, source=target):
        return next((e["ns"] for e in source if e["event"] == key), None)

    def span(a, b):
        if a is None or b is None:
            return None
        return round((b - a) / 1e6, 2)

    request = first("llm_request")
    token = first("first_token")
    synth = first("synthesis_input")
    pcm = first("first_pcm")
    end = first("provider_end", utterance)
    proposal = next(
        (
            e["ns"]
            for e in reversed(utterance)
            if e["event"] == "proposal" and request and e["ns"] <= request
        ),
        None,
    )
    voiced = first("voiced_pcm")
    last = next((e.get("last_voice_ns") for e in events if e["event"] == "input_stats"), None)
    if last and end and last > end:
        last = None
    usages = [e for e in events if e["event"] == "usage"]

    def cnt(label):
        return sum(e["event"] == label for e in events)

    return dict(
        provider_end_ms=span(last or None, end),
        request_vs_end_ms=span(end, request),
        model_ms=span(request, token),
        synthesis_ms=span(synth, pcm),
        proposal_lead_ms=span(proposal, end),
        timed_attempt_id=chosen,
        text_buffer_ms=span(token, synth),
        model_to_audio_ms=span(request, voiced),
        turn_to_audio_ms=span(end, voiced),
        proposals=cnt("proposal"),
        requests=cnt("llm_request"),
        cancellations=cnt("cancelled"),
        output_tokens=sum((u.get("output_tokens") or 0) for u in usages),
        input_tokens=sum((u.get("input_tokens") or 0) for u in usages),
        tts_chars=next((e["tts_chars"] for e in events if e["event"] == "input_stats"), 0),
    )
