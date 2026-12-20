"""Return-channel audit of interruptions, separate from ordinary offer scoring.

Send no audio. Each manually verified replacement is bound to a recording
digest and its first separate voiced region. Unverified onsets get no credit.
Listener acknowledgments and stop commands never receive answer credit.
For a command, new marks an optional, verified receipt of the instruction.
"""

import argparse
import json
from pathlib import Path

import soundfile as sf

from bench.development import sheet
from bench.outcomes import audit
from bench.scoring import speech_regions
from bench.trial import load_plan, sha


def elapsed(a, b, rate):
    return None if a is None else round((a - b) * 1000 / rate, 3)


def evidence(folder):
    plan, entries = load_plan(folder)
    for label in plan["calls"]:
        saved = [e for e in entries if e["state"] == "recorded" and e["label"] == label]
        if not saved:
            yield dict(run=folder.name, worker=label, key=folder.name + "/" + label, missing=True)
            continue
        (record,) = saved
        src = folder / (label + ".json")
        flac = src.with_suffix(".flac")
        digest = sha(flac)
        if sha(src) != record["record_sha256"] or digest != record["audio_sha256"]:
            raise ValueError("Changed trial")
        data = json.loads(src.read_text())
        pcm, rate = sf.read(flac, dtype="int16")
        words = audit(src, pcm[:, 1])
        if words is None:
            raise ValueError("Review the receiver audio before judging interruptions")
        turns = data["turns"]
        for i, t in enumerate(turns[:-1]):
            if not t.get("interrupt"):
                continue
            following = turns[i + 1]
            stop = turns[i + 2]["start"] if i + 2 < len(turns) else len(pcm)
            end = following["end"]
            start = next(
                a for a, b in speech_regions(pcm[:, 0], rate) if b > following["start"] and a < end
            )
            lead = t["first"]
            regions = [(a, b) for a, b in speech_regions(pcm[:, 1], rate) if b > start and a < stop]
            heard = " ".join(
                w.get("punctuated_word", w["word"])
                for w in words
                if w["end"] * rate > start - rate * 0.3 and w["start"] * rate < stop
            )
            yield dict(
                run=folder.name,
                worker=label,
                key=folder.name + "/" + label + f"/{i + 2}",
                missing=False,
                route="SIP" if rate == 8000 else "WebRTC",
                digest=digest,
                strategy=data["variant"]["strategy"],
                isolated_input=bool(data["variant"].get("isolated_input")),
                rate=rate,
                start=start,
                end=end,
                lead=lead,
                old_start=t["ms"],
                request=following["text"],
                raw=following["ms"],
                aligned=t["aligned"] and following["aligned"],
                regions=regions,
                heard=heard,
            )


def assess(item, decision):
    if item["missing"]:
        return dict(key=item["key"], missing=True)
    if (
        decision.get("digest") != item["digest"]
        or not decision.get("note")
        or decision["listened"] != "yes"
    ):
        raise ValueError("Missing listening judgment or changed recording")
    acknowledgment = decision["kind"] == "acknowledgment"
    command = decision["kind"] == "command"
    if not (acknowledgment or command) and decision["kind"] != "replacement":
        raise ValueError("Unclassified interruption")
    a, b, r = item["start"], item["end"], item["rate"]
    index = decision["new"]
    parts = item["regions"]
    if index is not None and (type(index) is not int or not 0 <= index < len(parts) or acknowledgment):
        raise ValueError("Invalid replacement region")
    earlier = parts[:index] if not acknowledgment else []
    overlap = sum(max(0, min(b, right) - max(a, left)) for left, right in earlier)
    # Any sound before the verified answer counts, including an unintelligible
    # burst. Report when continuous output stopped and how much then returned.
    old_end = max((right for _, right in earlier), default=a)
    continuing = bool(earlier and earlier[0][0] <= a)
    cut = earlier[0][1] if continuing else a
    returns = earlier[int(continuing) :]
    first = parts[index][0] if index is not None else None
    clear = item["aligned"] and item["lead"] is not None and a > item["lead"]
    if type(decision["valid"]) is not bool:
        raise ValueError("Invalid listening judgment")
    replacement = decision["kind"] == "replacement"
    useful = bool(replacement and clear and decision["valid"] and first is not None and first >= b)
    # Require audible speech in progress when interrupted. A natural gap
    # cannot establish that the command caused a stop. A receipt spoken
    # over the caller is still a failure. Retain all residual old audio.
    stopped = bool(clear and continuing and decision["valid"] and (first is None or first >= b))
    # A pause can keep the same answer yet be very audible. Look for the
    # largest internal gap starting from the listener's onset through one
    # second after they finish. Include the whole gap, never trailing silence.
    # This describes the return channel and cannot attribute a gap to a hold.
    pauses = [right[0] - left[1] for left, right in zip(parts, parts[1:], strict=False) if a <= left[1] < b + r]
    window = acknowledgment and clear and parts and parts[0][0] <= a and parts[-1][1] > b
    return dict(
        key=item["key"],
        missing=False,
        kind=decision["kind"],
        route=item["route"],
        strategy=item["strategy"],
        isolated_input=item.get("isolated_input", False),
        lead_ms=elapsed(a, item["lead"], r) if item["lead"] is not None else None,
        input_ms=elapsed(b, a, r),
        raw_ms=item["raw"],
        interrupted_answer_ms=item["old_start"],
        initial_cut_ms=elapsed(cut, a, r) if not acknowledgment else None,
        later_bursts_ms=[(elapsed(x, a, r), elapsed(y, a, r)) for x, y in returns]
        if not acknowledgment
        else None,
        old_ends_ms=elapsed(old_end, a, r) if not acknowledgment else None,
        overlap_ms=elapsed(overlap, 0, r) if not acknowledgment else None,
        old_regions=len(earlier) if not acknowledgment else None,
        replacement_ms=elapsed(first, b, r) if replacement else None,
        verified_replacement=useful if replacement else None,
        verified_in_time=bool(useful and 0 <= first - b and 2 * (first - b) < r)
        if replacement
        else None,
        command_receipt_ms=elapsed(first, b, r) if command else None,
        command_stopped=stopped if command else None,
        command_under_500=bool(stopped and 2 * (old_end - a) < r) if command else None,
        restraint=bool(clear and decision["valid"]) if acknowledgment else None,
        acknowledgment_gap_ms=elapsed(max(pauses, default=0), 0, r) if window else None,
        aligned=item["aligned"],
        note=decision["note"],
        heard=item["heard"],
        digest=item["digest"],
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("runs", type=Path, nargs="+")
    p.add_argument("--decisions", type=Path)
    p.add_argument("--output", type=Path)
    a = p.parse_args()
    items = [i for f in a.runs for i in evidence(f)]
    if not a.decisions:
        for i in items:
            if i["missing"]:
                print(i["key"], "unrecorded")
                continue
            print(i["key"], i["digest"][:9], i["heard"])
            print([tuple(elapsed(t, i["start"], i["rate"]) for t in region) for region in i["regions"]])
        return
    decisions = json.loads(a.decisions.read_text())
    if set(decisions) != {i["key"] for i in items}:
        raise ValueError("Unmatched review")
    result = [assess(i, decisions[i["key"]]) for i in items]
    keys = list(dict.fromkeys(k for row in result for k in row))
    sheet(a.output, [{k: row.get(k) for k in keys} for row in result])


if __name__ == "__main__":
    main()
