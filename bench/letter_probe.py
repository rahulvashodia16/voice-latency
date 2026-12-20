"""Development-only speech screen. No answer generation or active substitution."""

import argparse
import ast
import asyncio
import csv
import json
import math
import os
import random
import re
import time
from pathlib import Path

import aiohttp

from bench.challenges import speak
from bench.context_hint import extract
from bench.end_confidence import LEAD, TAIL, Probe, Trace, digest, pack, play
from bench.paired import controller_lock
from bench.transcription import edits, words
from bench.trial import durable, sha
from control.admission import RecordedMeter
from workers.adaptive import Adaptive
from workers.assisted import Assisted
from workers.cloud import LEDGER
from workers.turn_policy import Planner, identity

PAPER = Path("results/engineering/hearing/letters")
PIN = "0872fccb80255a2d5e5bb9f9b4f20853dcc9ac8b75cb660f3750436ffafc4df4"
CASES = "05a7d86b0b72d14fde382f4e001b92fc9b0f50fbaab676a513355c518f9f552b"
VOICES = ("Karen", "Rishi")
COLUMNS = ("target", "near", "plain")
SEED = 237241
FILES = (
    PAPER / "PROTOCOL.md",
    PAPER / "locked.py.txt",
    PAPER / "cases.json",
    *(
        Path("bench", x + ".py")
        for x in (
            "letter_probe",
            "context_hint",
            "challenges",
            "end_confidence",
            "trial",
            "transcription",
            "scoring",
            "paired",
        )
    ),
    *(
        Path("workers", x + ".py")
        for x in (
            "voice_input",
            "adaptive",
            "assisted",
            "turn_policy",
            "recognize",
            "check_speech",
            "cloud",
        )
    ),
    Path("control/budget.py"),
    Path("control/admission.py"),
)


def material():
    locked = PAPER / "locked.py.txt"
    source = PAPER / "cases.json"
    rule = Path("bench/context_hint.py")
    if sha(locked) != PIN or sha(source) != CASES:
        raise ValueError("Unexpected source material")
    if ast.dump(ast.parse(locked.read_text())) != ast.dump(ast.parse(rule.read_text())):
        raise ValueError("Signal rule changed")
    cases = json.loads(source.read_text())
    if len(cases) != 12 or len({r["letters"] for r in cases}) != 12:
        raise ValueError("Unexpected panel")
    for r in cases:
        if set(r) != {"notes", "letters", *COLUMNS} or not re.fullmatch("[A-Z]{2,5}", r["letters"]):
            raise ValueError("Unexpected prompt")
        if r["letters"] not in r["target"].split() or r["letters"] not in r["notes"]:
            raise ValueError("Missing target")
    return cases


def schedule():
    rng = random.Random(SEED)
    order = []
    for col in range(3):
        block = [(i, COLUMNS[(i + col) % 3]) for i in range(12)]
        rng.shuffle(block)
        order.extend(block)
    for voice, seq in zip(VOICES, (order, order[::-1]), strict=True):
        for offset in range(0, len(seq), 12):
            yield f"{voice}-{offset // 12 + 1}", voice, seq[offset : offset + 12]


def plan(root, *, render):
    cases = material()
    blocks = []
    for name, voice, seq in schedule():
        file = root / (name + ".pcm")
        if render:
            tape, cuts = pack(speak(cases[i][col], voice) for i, col in seq)
            with file.open("xb") as out:
                out.write(tape)
            with file.with_suffix(".json").open("x") as out:
                durable(out, cuts)
        cuts = json.loads(file.with_suffix(".json").read_text())
        duration = file.stat().st_size / 32
        if (
            not duration.is_integer()
            or len(cuts) != len(seq)
            or cuts[-1][1] != duration
            or cuts[0][0] != 0
            or any(a[1] != b[0] for a, b in zip(cuts, cuts[1:], strict=False))
            or any(r - left <= LEAD + TAIL or left % 20 or r % 20 for left, r in cuts)
        ):
            raise ValueError("Broken cut list")
        blocks.append(
            dict(
                name=name,
                voice=voice,
                order=[list(x) for x in seq],
                cuts=cuts,
                ms=int(duration),
                sha=sha(file),
            )
        )
    return dict(
        blocks=blocks,
        sources={str(p): sha(p) for p in FILES},
        seed=SEED,
        mode="v2-retry",
        rate=16000,
        nominal_micros=sum(math.ceil((b["ms"] + 2000) / 60000) for b in blocks) * Assisted.rate,
    )


class Passive(Planner):
    """Let the production planner accumulate evidence but never start a generation."""

    def observe(self, *args, **kwargs):
        super().observe(*args, **kwargs)
        return None


class LocalTrace(Trace):
    def __init__(self, record):
        super().__init__(record)
        self.local = []

    def log(self, event, **data):
        if event in {
            "resumed",
            "continuation",
            "confirmed",
            "speech_start",
            "endpoint_abandoned",
            "minimum_pause",
            "withheld",
        }:
            self.local.clear()
        if event == "preview" and data["source"] == "local":
            self.local.append(data["text"])
        if event in {
            "preview_unavailable",
            "preview_connected",
            "preview_disconnected",
            "preview_disabled",
        }:
            self.record.setdefault("decoder", []).append(dict(event=event, **data))
        super().log(event, **data)


class LetterProbe(Probe):
    propose = Adaptive.propose

    def clear(self, *, split=False):
        super().clear(split=split)
        if split:
            raise RuntimeError("Probe never carries a split")
        self.planner = Passive(coordinate=True, max_speech=1)
        self.trace.local.clear()

    def select(self, text, scores=()):
        ordinary = self.planner.final(text, scores) != identity(text)
        super().select(text, scores)
        row = self.trace.record["events"][-1]
        if row["event"] != "candidate":
            raise ValueError("No observation")
        row.update(ordinary=ordinary, previews=self.trace.local.copy())


async def measure(client, tape):
    record = dict(events=[], slip_ms=0, requested=digest(tape))
    trace = LocalTrace(record)
    meter = RecordedMeter(LEDGER, trace)
    try:
        stream = Assisted(client, trace, meter, preview_asr="v2-retry")
        probe = LetterProbe(stream, trace, False)
        try:
            async with asyncio.timeout(12):
                await stream.start()
            trace.start = time.monotonic()
            async with asyncio.timeout(len(tape) / 32000 + 4):
                await play(probe, tape, record)
            if record["sent"] != record["requested"]:
                raise ValueError("Different microphone")
        except (OSError, aiohttp.ClientError, TimeoutError, RuntimeError, ValueError) as error:
            if "spending limit" in str(error).lower():
                raise
            record["error"] = type(error).__name__
        finally:
            await stream.close()
        return record
    finally:
        meter.close()


async def collect(root, spec):
    if not os.getenv("DEEPGRAM_API_KEY"):
        raise ValueError("Missing Deepgram configuration")
    with controller_lock(LEDGER.parent), (root / "observed.jsonl").open("x") as out:
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as client:
            for b in spec["blocks"]:
                tape = (root / (b["name"] + ".pcm")).read_bytes()
                if digest(tape) != b["sha"] or spec != plan(root, render=False):
                    raise ValueError("Changed input or method")
                durable(out, dict(block=b["name"], started=True))
                record = await measure(client, tape)
                durable(out, dict(block=b["name"], record=record))
                print(
                    b["name"],
                    "candidates",
                    sum(e["event"] == "candidate" for e in record["events"]),
                    "slip",
                    record["slip_ms"],
                    "error",
                    record.get("error"),
                    flush=True,
                )
                if record.get("error"):
                    raise RuntimeError("Failed observation, retain remaining offers as missing")


def disposition(events, notes, ok):
    """No reference, expected letters, action, output or history can affect a signal."""
    candidates = [e for e in events if e["event"] == "candidate"]
    gates = [e for e in events if e["event"] == "minimum_pause"]
    usable = (
        ok
        and len(candidates) == 1
        and len(gates) == 1
        and candidates[0]["turn"] == gates[0]["turn"]
        and candidates[0]["at"] <= gates[0]["at"]
        and not any(e["event"] == "withheld" for e in events)
    )
    observed = " ".join(e["text"] for e in candidates)
    row = dict(
        primary=observed,
        ends=len(candidates),
        gates=len(gates),
        eligible=bool(usable),
        preview="",
        existing=None,
        signal=None,
    )
    if usable:
        (candidate,) = candidates
        preview = candidate["previews"]
        row.update(
            preview=preview[-1] if preview else "",
            existing=candidate["ordinary"],
            signal=extract(observed, notes, preview, existing_hint=candidate["ordinary"]),
        )
    return row


def review(spec, log):
    order = [b["name"] for b in spec["blocks"]]
    manifest = [(name, key) for name in order for key in ("started", "record")]
    raw = [json.loads(line) for line in log.read_text().splitlines()]
    data = {}
    if len(raw) > len(manifest):
        raise ValueError("Unexpected block")
    for (name, key), obj in zip(manifest, raw, strict=False):
        if set(obj) != {"block", key} or obj["block"] != name:
            raise ValueError("Wrong order or duplicate")
        if key == "started":
            if obj[key] is not True:
                raise ValueError("Invalid start")
        else:
            data[name] = obj[key]
    return data


def proposals(spec, records, cases):
    replies = []
    for b in spec["blocks"]:
        observed = records.get(b["name"], {"error": "MissingBlock", "events": []})
        ok = "error" not in observed
        if ok and (observed.get("requested") != b["sha"] or observed.get("sent") != b["sha"]):
            raise ValueError("Missing exact stream")
        for number, ((item, _), (first, stop)) in enumerate(zip(b["order"], b["cuts"], strict=True), 1):
            evs = [e for e in observed["events"] if first <= e["at"] < stop]
            replies.append(
                dict(
                    block=b["name"],
                    position=number,
                    error=observed.get("error"),
                    **disposition(evs, cases[item]["notes"], ok),
                )
            )
    return replies


def said(text, letters):
    w = words(text)
    return any(
        "".join(w[i:j]) == letters.casefold()
        for i in range(len(w))
        for j in range(i + 1, min(i + len(letters), len(w)) + 1)
    )


def grade(row, case, col):
    target = case["letters"]
    primary = said(row["primary"], target)
    proposed = row["signal"]
    kind = "none"
    if proposed:
        if not said(proposed["note_term"], target):
            kind = "other"
        elif col != "target":
            kind = "false"
        elif primary:
            kind = "redundant"
        else:
            kind = "potential"
    ref = words(case[col])
    return dict(
        question=case[col],
        letters=target,
        primary_letters=primary,
        preview_letters=said(row["preview"], target),
        reference_words=len(ref),
        edits=edits(ref, words(row["primary"])),
        outcome=kind,
    )


def sheet(path, rows):
    with path.open("x", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def report(root, spec, sealed, out):
    data = review(spec, root / "observed.jsonl")
    cases = material()
    evidence = proposals(spec, data, cases)
    frozen = json.loads((root / "proposals.json").read_text())
    if (
        frozen["rows"] != evidence
        or frozen["log"] != sha(root / "observed.jsonl")
        or frozen["plan"] != sha(root / "plan.json")
        or sealed != sha(root / "proposals.json")
    ):
        raise ValueError("Pre-score records changed")
    rows = []
    streams = []
    for b in spec["blocks"]:
        rec = data.get(b["name"], {"error": "MissingBlock"})
        streams.append(
            dict(
                voice=b["voice"],
                block=b["name"],
                sha=b["sha"],
                ms=b["ms"],
                returned=rec.get("sent"),
                slip_ms=rec.get("slip_ms"),
                micros=rec.get("micros"),
                error=rec.get("error"),
                decoder=json.dumps(rec.get("decoder", []), sort_keys=True),
            )
        )
        for item, col in b["order"]:
            row = evidence[len(rows)]
            rows.append(
                dict(voice=b["voice"], case=item + 1, column=col, **row, **grade(row, cases[item], col))
            )
            rows[-1]["signal"] = json.dumps(row["signal"], sort_keys=True)
    results = []
    for voice in (*VOICES, "both"):
        for col in COLUMNS:
            group = [r for r in rows if r["column"] == col and voice in ("both", r["voice"])]
            results.append(
                dict(
                    voice=voice,
                    column=col,
                    offered=len(group),
                    missing=sum(bool(r["error"]) for r in group),
                    eligible=sum(r["eligible"] for r in group),
                    split=sum(r["ends"] > 1 for r in group),
                    seen=sum(r["primary_letters"] for r in group),
                    eligible_missing=sum(r["eligible"] and not r["primary_letters"] for r in group),
                    preview_only=sum(r["preview_letters"] and not r["primary_letters"] for r in group),
                    existing=sum(bool(r["existing"]) for r in group),
                    **{
                        k: sum(r["outcome"] == k for r in group)
                        for k in ("potential", "false", "other", "redundant")
                    },
                    edits=sum(r["edits"] for r in group),
                    words=sum(r["reference_words"] for r in group),
                )
            )
    out.mkdir(parents=True, exist_ok=False)
    for p, series in (("items", rows), ("summary", results), ("streams", streams)):
        sheet(out / (p + ".csv"), series)
    with (out / "receipts.json").open("x") as f:
        durable(
            f,
            dict(
                plan=frozen["plan"],
                log=frozen["log"],
                seal=sealed,
                inputs=spec,
                files={p.name: sha(p) for p in sorted(out.glob("*.csv"))},
            ),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "check", "observe", "freeze", "report"])
    parser.add_argument("root", type=Path)
    parser.add_argument("--seal")
    parser.add_argument("--frozen")
    parser.add_argument("--paid", action="store_true")
    parser.add_argument("--out", type=Path)
    a = parser.parse_args()
    if (a.action == "observe") != a.paid:
        parser.error("Only observe must specify --paid")
    root = a.root
    receipt = root / "plan.json"
    if a.action == "prepare":
        root.mkdir(parents=True, exist_ok=False)
        config = plan(root, render=True)
        with receipt.open("x") as out:
            durable(out, config)
        print(sha(receipt), config["nominal_micros"])
        return
    config = plan(root, render=False)
    if sha(receipt) != a.seal or config != json.loads(receipt.read_text()):
        raise ValueError("Mismatched configuration")
    if a.action == "observe":
        asyncio.run(collect(root, config))
    elif a.action == "freeze":
        log = root / "observed.jsonl"
        ledger = review(config, log)
        target = root / "proposals.json"
        with target.open("x") as out:
            durable(
                out, dict(rows=proposals(config, ledger, material()), log=sha(log), plan=sha(receipt))
            )
        print(sha(target))
    elif a.action == "report":
        if not a.out or not a.frozen:
            parser.error("Report requires --out and --frozen")
        report(root, config, a.frozen, a.out)


if __name__ == "__main__":
    main()
