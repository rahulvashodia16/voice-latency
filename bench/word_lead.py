"""How much earlier can one extra locally predicted word supply the exact prompt?

Only development transcripts. Inference receives just the notes and a causal
prefix. Ship no data off the machine. No predictor gets to authorize speech.
Separate exact-match analysis from model inference. The unlimited and
capacity-aware timings are simulations, never returned audio or new scores.
"""

import argparse
import asyncio
import hashlib
import json
import re
import statistics
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import aiohttp

from bench.development import sheet
from bench.draft_pacing import DEVELOPMENT, Offer, collect
from bench.trial import durable, sha
from control.rooms import LOCAL, Lab, terminate
from workers.turn_policy import identity, tokens


@dataclass
class Example:
    source: str
    run: str
    label: str
    turn: int
    notes: str
    stream: list
    target: str


def public():
    manifest = Path("bench/callers/public/input.json")
    turns = json.loads(manifest.read_text())["turns"]
    events = {}
    for log in sorted(Path("runs/screen").glob("rec-decode-*.jsonl")):
        for line in log.read_text().splitlines():
            row = json.loads(line)
            kind, i = row["system"], row["index"]
            if kind not in ("regional-en", "local"):
                continue
            item = turns[i - 1]
            if item["file"] != row["source"] or sha(manifest.parent / item["file"]) != row["sha256"]:
                raise ValueError("Wrong audio or source")
            rows = events.setdefault(i, {})
            if kind in rows:
                raise ValueError("Duplicate")
            rows[kind] = row
    for i, item in enumerate(turns, 1):
        rows = events[i]
        if set(rows) != {"regional-en", "local"}:
            raise ValueError("Missing decoder")
        main = rows["regional-en"]
        final = [e for e in main["events"] if e["event"] == "EndOfTurn" and e["text"]]
        if len(final) != 1 or final[0]["text"] != main["transcript"]:
            raise ValueError("Expected single final")
        cutoff = final[0]["time_ms"]
        events_for_turn = []
        for kind, row in rows.items():
            for e in row["events"]:
                if e["time_ms"] >= cutoff or not e["text"]:
                    continue
                events_for_turn.append(
                    Offer(
                        e["time_ms"] - item["end_ms"],
                        "local" if kind == "local" else "primary",
                        e["text"],
                        eager=kind != "local" and e["event"] == "EagerEndOfTurn",
                        confidence=(e.get("confidence") or 0) if kind != "local" else 0,
                        segment=len(e["text"].split()),
                    )
                )
        events_for_turn.sort(key=lambda o: o.at)
        events_for_turn.append(Offer(cutoff - item["end_ms"], "end", main["transcript"]))
        yield Example(
            "public", "screen", item["file"], i, "", events_for_turn, identity(main["transcript"])
        )


def examples():
    cases, coverage = collect()
    notes = {}
    for group in json.loads((DEVELOPMENT / "pacing" / "index.json").read_text()):
        for name in group["runs"]:
            notes[name] = json.loads(Path(group["manifest"]).read_text()).get("notes", "")
    result = [
        Example("conversation", name, label, i, notes[name], stream, target)
        for (name, label, i), (stream, target) in cases.items()
    ]
    result.extend(public())
    return result, coverage


def prefixes(example):
    seen = set()
    for event in example.stream:
        if event.source in ("split", "end"):
            # Any split cancels speculative work. A later segment can
            # build its own history, without sharing an earlier prediction.
            seen.clear()
            yield event
        elif event.source in ("primary", "local"):
            text = identity(event.text)
            if not text or text in seen:
                continue
            seen.add(text)
            yield event._replace(text=text)


def eligible(text):
    return 3 <= len(text.split()) <= 48 and len(text) <= 384 and not any(c in text for c in "<>\r\n")


def key(notes, text):
    return hashlib.sha256(json.dumps([notes, text], ensure_ascii=False).encode()).hexdigest()


def schedule(cases):
    jobs = {}
    for row in cases:
        for e in prefixes(row):
            if e.source in ("primary", "local") and eligible(e.text):
                jobs.setdefault(key(row.notes, e.text), (row.notes, e.text))
    return jobs


def prompt(notes, prefix):
    # Ordinary raw sentence continuation. No example, answer, end marker
    # from the eventual transcript, time or speaker information.
    return (f"Call notes: {notes}\n\n" if notes else "") + "Phone conversation\nCaller: " + prefix


def proposed(text, continuation, *, strict=True):
    # An inferred word is a private cache key only. Keep the prefix, case,
    # numbers, internal punctuation and all other distinctions verbatim.
    if not eligible(text):
        return ""
    match = re.fullmatch(r" ([^\W\d_][^\W\d_'\-’]{0,39})([?!.])\s*", continuation)
    if match:
        return text + " " + match[1]
    if not strict:
        match = re.match(r" ([^\W\d_]{1,40})(?:\s|[?!.;,])", continuation)
        if match:
            return text + " " + match[1]
    return ""


async def predict(http, model, notes, prefix):
    t = time.monotonic()
    async with http.post(
        "completions",
        json={
            "model": model,
            "prompt": prompt(notes, prefix),
            "max_tokens": 4,
            "temperature": 0,
            "stream": False,
            "stop": ["\n"],
            "seed": 101,
        },
        allow_redirects=False,
    ) as response:
        if response.status != 200:
            raise RuntimeError(f"Local continuation unavailable ({response.status})")
        info = await response.json()
    return dict(delta=info["choices"][0]["text"], elapsed=round((time.monotonic() - t) * 1000, 3))


async def generate(jobs, folder, *, large=False):
    # One deterministic pass per unique input offline. Charge its elapsed
    # time every time it occurs in a simulation. No cache in any live call.
    folder.mkdir(parents=True, exist_ok=False)
    host = Lab(local=True, interactive=True, large=large)
    try:
        config = await host._start_model("")
        with (folder / "predictions.jsonl").open("x") as out:
            async with aiohttp.ClientSession(
                base_url=config["base_url"] + "/",
                headers={"Authorization": "Bearer " + config["api_key"]},
                timeout=aiohttp.ClientTimeout(total=30),
            ) as http:
                for i, (k, (notes, text)) in enumerate(jobs.items(), 1):
                    prediction = await predict(http, host.local_model, notes, text)
                    durable(out, dict(key=k, **prediction))
                    if i % 100 == 0 or i == len(jobs):
                        print(i, "of", len(jobs), flush=True)
    finally:
        await terminate(host.model)
        host.budget.close()
    data = dict(
        model=host.local_model,
        weights=sha(LOCAL / "models" / ("qwen-4b.gguf" if large else "qwen.gguf")),
        code=sha(Path(__file__)),
        file=sha(folder / "predictions.jsonl"),
    )
    (folder / "model.json").write_text(json.dumps(data, indent=2) + "\n")


def load(jobs, folder):
    plan = json.loads((folder / "model.json").read_text())
    path = folder / "predictions.jsonl"
    if plan["file"] != sha(path):
        raise ValueError("Changed predictions")
    results = {}
    for line in path.read_text().splitlines():
        item = json.loads(line)
        if item["key"] in results or item["elapsed"] <= 0:
            raise ValueError("Duplicate prediction or timing error")
        results[item["key"]] = item
    if results.keys() != jobs.keys():
        raise ValueError("Unmatched snapshot")
    return results


def arrivals(example):
    # Restrict diagnostics to the portion within the final selection.
    # Later speech abandoned earlier work and caused it to be discarded.
    sequence = []
    for offer in prefixes(example):
        if offer.source == "split":
            sequence = []
        else:
            sequence.append(offer)
    if not sequence or sequence[-1].source != "end" or identity(sequence[-1].text) != example.target:
        raise ValueError("Unknown final")
    return sequence


def bounds(example):
    sequence = arrivals(example)
    words = tokens(example.target)
    for threshold in (-500, -300, -200, -120, -100, 0, 100, 200):
        observed = [o.text for o in sequence if o.at < threshold and o.source != "end"]
        exact = example.target in observed
        almost = example.target.rpartition(" ")[0]
        sizes = [
            len(words) - len(w) for text in observed if (w := tokens(text)) and words[: len(w)] == w
        ]
        yield dict(
            threshold=threshold,
            any_text=int(bool(observed)),
            exact=int(exact),
            normalized=int(0 in sizes),
            up_to_one=int(any(n <= 1 for n in sizes)),
            up_to_two=int(any(n <= 2 for n in sizes)),
            eligible_one_more=int(not exact and eligible(almost) and almost in observed),
            from_notes=int(
                not exact
                and eligible(almost)
                and almost in observed
                and words[-1] in tokens(example.notes)
            ),
        )


def upper(cases):
    for group in sorted({row.source for row in cases}):
        table = {}
        n = 0
        for example in cases:
            if example.source != group:
                continue
            n += 1
            for row in bounds(example):
                at = row.pop("threshold")
                table.setdefault(at, Counter()).update(row)
        for at, values in table.items():
            yield dict(source=group, n=n, before_ms=at, **values)


def estimate(example, predictions, *, strict=True, capacity=1):
    # No answer generation here. The busy clock approximates a one-lane
    # decoder, expires guesses on supersession, and spends a per-turn cap.
    # The internal simulation never sees the target until the last step.
    seen = {}
    guesses = {}
    busy_until = -float("inf")
    active = None
    started = cancelled = expired = 0
    for event in prefixes(example):
        if event.source == "split":
            active = None
            guesses.clear()
            seen.clear()
            continue
        if active and event.at >= busy_until:
            if active not in seen and active not in guesses and (not capacity or started < capacity):
                guesses[active] = busy_until
                started += 1
            active = None
        if event.source == "end":
            seen.setdefault(identity(event.text), event.at)
            active = None
            continue
        seen.setdefault(event.text, event.at)
        if active is not None:
            cancelled += 1
            active = None
        if (capacity and started >= capacity) or not eligible(event.text):
            continue
        if event.at < busy_until:
            expired += 1
            continue
        pred = predictions[key(example.notes, event.text)]
        busy_until = event.at + pred["elapsed"]
        active = proposed(event.text, pred["delta"], strict=strict) or None
    wait = seen[example.target]
    new = min(wait, guesses.get(example.target, wait))
    return dict(
        source=example.source,
        run=example.run,
        label=example.label,
        turn=example.turn,
        boundary="punctuation" if strict else "word",
        cap=capacity,
        started=started,
        superseded=cancelled,
        overlap=expired,
        available_ms=round(wait, 3),
        estimated_ms=round(new, 3),
        gained_ms=round(wait - new, 3),
        exact_advance=int(new < wait),
        earlier75=int(new <= wait - 75),
    )


def report(cases, records, out):
    data = []
    summary = []
    for group in sorted({row.source for row in cases}):
        for strict in (True, False):
            for cap in (1, 2, 0):
                items = [
                    estimate(item, records, strict=strict, capacity=cap)
                    for item in cases
                    if item.source == group
                ]
                data.extend(items)
                summary.append(
                    dict(
                        source=group,
                        n=len(items),
                        boundary=items[0]["boundary"],
                        cap=cap,
                        candidates=sum(r["started"] for r in items),
                        earlier=sum(r["exact_advance"] for r in items),
                        earlier75=sum(r["earlier75"] for r in items),
                        before200_prior=sum(r["available_ms"] < -200 for r in items),
                        before200_predict=sum(r["estimated_ms"] < -200 for r in items),
                        before_end_prior=sum(r["available_ms"] < 0 for r in items),
                        before_end_predict=sum(r["estimated_ms"] < 0 for r in items),
                    )
                )
    print(
        "distinct inference timings",
        len(records),
        "median ms",
        statistics.median(r["elapsed"] for r in records.values()),
    )
    sheet(out / "predicted.csv", data)
    sheet(out / "summary.csv", summary)


async def main(args):
    cases, coverage = examples()
    jobs = schedule(cases)
    print("Distinct local prompts", len(jobs))
    args.out.mkdir(exist_ok=True, parents=True)
    sheet(args.out / "sources.csv", coverage)
    sheet(args.out / "limits.csv", list(upper(cases)))
    if args.generate:
        await generate(jobs, args.folder, large=args.large)
    if args.generate or args.review:
        records = load(jobs, args.folder)
        report(cases, records, args.out)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("out", type=Path)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--generate", action="store_true")
    mode.add_argument("--review", action="store_true")
    cli.add_argument("--large", action="store_true")
    asyncio.run(main(cli.parse_args()))
