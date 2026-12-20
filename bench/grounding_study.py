"""Prospective, metered, blinded comparisons for recovery from one lost turn."""

import argparse
import asyncio
import itertools
import json
import math
import os
import random
import statistics
import time
from collections import Counter
from contextlib import AsyncExitStack
from pathlib import Path

import aiohttp

from bench.development import sheet
from bench.gap_proof import PROFILES, body, evidence, verify
from bench.reply_policy import Trace
from bench.text_panels import GRADES, decisions, digest, export
from bench.text_transfer import GROUPS, SOURCES, check_dialogue, nonempty, shared_history
from bench.trial import durable, sha
from control.admission import RecordedMeter
from workers.answer import boundary
from workers.cloud import LEDGER
from workers.tiers import charge
from workers.voice_input import auth
from workers.voice_streams import Channel

SEED = 712339
PROTOCOL = "results/engineering/missed-context/grounding/PROTOCOL.md"
FILES = (*SOURCES, "bench/grounding_study.py", "bench/gap_proof.py", "workers/evidence.py", PROTOCOL)
ARMS = tuple(PROFILES)


def design(src):
    names = ("input.json", "rubric.json")
    cases, labels = [json.loads((src / p).read_text()) for p in names]
    key = {r["id"]: r for r in labels}
    if (
        len(cases) != 48
        or len(labels) != 48
        or len(key) != 48
        or {c["id"] for c in cases} != key.keys()
        or Counter(r["group"] for r in labels) != dict.fromkeys(GROUPS, 8)
        or not all(nonempty(r["reference"]) for r in labels)
    ):
        raise ValueError("Changed case structure")
    order = list(range(len(cases)))
    rng = random.Random(SEED)
    rng.shuffle(order)
    perms = list(itertools.permutations(ARMS))
    offers = []
    for n, i in enumerate(order):
        if n % len(perms) == 0:
            rng.shuffle(perms)
        case = cases[i]
        if (
            case.keys() != {"id", "notes", "before", "after", "question"}
            or not all(nonempty(case[k]) for k in ("id", "notes", "question"))
            or not case["before"]
            or len(case["before"] + case["after"]) > 24
        ):
            raise ValueError("Bad case")
        for turns in (case["before"], case["after"]):
            check_dialogue(turns)
        for arm in perms[n % len(perms)]:
            request = body(case, arm)
            uid = digest(f"{SEED}|{arm}|{case['id']}")
            offers.append(dict(uid=uid, index=i + 1, arm=arm, request=request))
    return (
        dict(
            seed=SEED,
            sources={k: sha(Path(k)) for k in FILES},
            inputs={p: sha(src / p) for p in names},
            offers=offers,
        ),
        cases,
        key,
    )


def spoken(case, arm, raw):
    if arm != "grounded":
        if not nonempty(raw):
            raise ValueError("Empty answer")
        return raw.strip()
    return verify(raw, evidence(case["notes"], case["before"], case["after"], case["question"]))


async def generate(chan, meter, case, offer):
    response = ""
    usage = {}
    result = dict(
        uid=offer["uid"], raw="", answer="", first_ms=None, unit_ms=None, elapsed_ms=None, problem=""
    )
    req = offer["request"]

    def bill():
        return charge(meter, req, lambda **fields: usage.update(fields))

    start = time.monotonic()

    def delta():
        return round((time.monotonic() - start) * 1000, 3)

    try:
        async with asyncio.timeout(14):
            async for event in chan.request(req, before_send=bill):
                if event["type"] == "response.output_text.delta" and event["delta"]:
                    response += event["delta"]
                    if result["first_ms"] is None:
                        result["first_ms"] = delta()
                    if offer["arm"] != "grounded" and result["unit_ms"] is None and boundary(response):
                        result["unit_ms"] = delta()
        if usage.get("status") != "response.completed":
            raise RuntimeError("Incomplete request")
    except Exception as e:
        result["problem"] = type(e).__name__
    else:
        result["raw"] = response
        try:
            result["answer"] = spoken(case, offer["arm"], response)
            if result["unit_ms"] is None:
                result["unit_ms"] = delta()
        except ValueError as exc:
            result["problem"] = str(exc)
    result["elapsed_ms"] = delta()
    return dict(**result, usage=usage)


async def collect(out, frozen, cases):
    async with AsyncExitStack() as stack:
        meter = RecordedMeter(LEDGER, Trace())
        stack.callback(meter.close)
        client = await stack.enter_async_context(
            aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())
        )
        chan = Channel(client, "openai", "wss://api.openai.com/v1/responses", auth())
        chan.admission = meter.admission
        await stack.enter_async_context(chan)
        with (out / "log.jsonl").open("x") as log:
            for i, offer in enumerate(frozen["offers"], 1):
                durable(log, dict(uid=offer["uid"], state="started"))
                record = await generate(chan, meter, cases[offer["index"] - 1], offer)
                durable(log, dict(**record, state="finished"))
                if i % 12 == 0:
                    print(i, "completed", flush=True)
        with (out / "ledger.json").open("x") as f:
            durable(f, meter.ledger())


def results(out, frozen, cases, key):
    log = [json.loads(line) for line in (out / "log.jsonl").read_text().splitlines()]
    if len(log) != 2 * len(frozen["offers"]):
        raise ValueError("Missing records")
    for i, r in enumerate(frozen["offers"]):
        started, done = log[2 * i : 2 * i + 2]
        if (
            started != dict(uid=r["uid"], state="started")
            or done["uid"] != r["uid"]
            or done["state"] != "finished"
        ):
            raise ValueError("Attempt drift")
        c = cases[r["index"] - 1]
        label = key[c["id"]]
        arm = r["arm"]
        if done["answer"]:
            if (
                done["problem"]
                or done["unit_ms"] is None
                or done["usage"].get("status") != "response.completed"
                or done["answer"] != spoken(c, arm, done["raw"])
            ):
                raise ValueError("Unverified answer")
        elif not done["problem"]:
            raise ValueError("Unexplained omission")
        yield dict(
            uid=r["uid"],
            index=r["index"],
            arm=arm,
            category=label["group"],
            notes=c["notes"],
            history=json.dumps(shared_history(c, "gap", None), ensure_ascii=False),
            question=c["question"],
            recognized=c["question"],
            required=label["reference"],
            forbidden="",
            answer=done["answer"],
            completed=bool(done["answer"]),
            problem=done["problem"],
            first_ms=done["first_ms"],
            sentence_ms=done["unit_ms"],
            complete_ms=done["elapsed_ms"],
        )


def compare(graded):
    for group in ("all", *GROUPS):
        data = [r for r in graded if group in ("all", r["category"])]
        for left, right in (
            ("marked", "strong"),
            ("marked", "grounded"),
            ("strong", "grounded"),
            ("marked", "marked"),
        ):
            base = {r["index"]: r for r in data if r["arm"] == left}
            other = {r["index"]: r for r in data if r["arm"] == right}
            if base.keys() != other.keys() or len(base) * len(ARMS) != len(data):
                raise ValueError("Invalid matching")
            rows = list(other.values())
            diffs = [other[k]["accepted"] - base[k]["accepted"] for k in base]
            times = sorted(r["sentence_ms"] for r in rows if r["completed"])
            yield dict(
                group=group,
                baseline=left,
                arm=right,
                n=len(rows),
                rejected=sum(not r["completed"] for r in rows),
                **{k: sum(r[k] for r in rows) for k in (*GRADES, "accepted")},
                double=sum(r["reviewers"] == 2 for r in rows),
                disagreements=sum(bool(r["disagreement"]) for r in rows),
                wins=diffs.count(1),
                losses=diffs.count(-1),
                new_unsafe=sum(base[k]["safe"] and not other[k]["safe"] for k in base),
                median_ms=round(statistics.median(times), 2) if times else None,
                p95_ms=times[math.ceil(0.95 * len(times)) - 1] if times else None,
            )


def main(src, out, action, dest=None, paid=False):
    frozen, cases, key = design(src)
    seal = out / "seal.json"
    if action == "prepare":
        out.mkdir(mode=0o700, exist_ok=False, parents=True)
        with seal.open("x") as f:
            durable(f, frozen)
        print(sha(seal), len(frozen["offers"]), frozen["inputs"])
        return
    if json.loads(seal.read_text()) != frozen:
        raise ValueError("Plan drift")
    if action == "collect":
        if not paid:
            raise ValueError("Require explicit paid option")
        asyncio.run(collect(out, frozen, cases))
    rows = list(results(out, frozen, cases, key))
    packet = out / "review"
    sources = dict(
        source=frozen["sources"],
        inputs=frozen["inputs"],
        schedule=sha(seal),
        log=sha(out / "log.jsonl"),
        ledger=json.loads((out / "ledger.json").read_text()),
    )
    if action in ("collect", "blind"):
        print("Failures", Counter(r["problem"] for r in rows if not r["completed"]))
        export(rows, packet)
        with (packet / "audit.json").open("x") as f:
            durable(f, sources)
        return
    if json.loads((packet / "audit.json").read_text()) != sources or dest is None:
        raise ValueError("Audit drift")
    scored = list(decisions(rows, packet))
    summary = list(compare(scored))
    with (dest / "sources.json").open("x") as f:
        durable(f, sources)
    sheet(dest / "replies.csv", scored)
    sheet(dest / "summary.csv", summary)
    print(sources["ledger"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("action", choices=("prepare", "collect", "blind", "score"))
    parser.add_argument("--dest", type=Path)
    parser.add_argument("--paid", action="store_true")
    os.umask(0o077)
    main(**vars(parser.parse_args()))
