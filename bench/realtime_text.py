"""Private, isolated text requests over three persistent OpenAI connections.

Use only the synthetic concise-dialogue development panel. No call, playback,
audio input, tools, references, recognized partials, prior server-side turns
or hosted conversation items. Meter and charge even the neutral warmups.
"""

import argparse
import asyncio
import itertools
import json
import math
import os
import random
import statistics
import time
import zipfile
from contextlib import AsyncExitStack
from pathlib import Path

import aiohttp

from bench import grounding_study, text_transfer
from bench.development import sheet
from bench.reply_policy import Trace
from bench.text_panels import GRADES, decisions, digest, export
from bench.trial import durable, sha
from control.admission import RecordedMeter
from workers.answer import boundary, instructions
from workers.cloud import LEDGER
from workers.tiers import DEFAULT, request_body
from workers.voice_input import auth
from workers.voice_streams import Channel

ROOT = Path(".local/work/hr-concise-01")
INPUTS = {
    "input.json": "63dacc03044d8ccbed1d21e0ea9436475821737e5e8abdad696c84c4e86402e7",
    "rubric.json": "cee6523bfdd213ce606b08e3a6666dd9f33ee28850929ea867d4d081ad959456",
}
SEED = 239650
MODELS = {"mini": "gpt-realtime-2.1-mini", "large": "gpt-realtime-2.1"}
ARMS = ("responses", *MODELS)
LIMIT = 256
FILES = (
    *text_transfer.SOURCES,
    "bench/realtime_text.py",
    "bench/grounding_study.py",
    "bench/development.py",
    "bench/trial.py",
    "control/admission.py",
    "control/budget.py",
    "tests/test_realtime_text.py",
    "results/engineering/development/realtime-text/PROTOCOL.md",
)


def cost(arm, n, m):
    if type(n) is not int or type(m) is not int or not (0 < n <= 100000 and 0 < m <= LIMIT):
        raise ValueError("Invalid usage")
    # Integer tenths of a microdollar per token. Ignore any cache discount.
    a, b = {"mini": (6, 24), "large": (40, 240)}[arm]
    return (a * n + b * m + 9) // 10


def dialogue(o):
    return [*o["history"], {"role": "user", "content": o["text"]}]


def packet(o):
    messages = []
    for msg in dialogue(o):
        role = msg["role"]
        field = {"user": "input_text", "assistant": "output_text"}[role]
        messages.append(dict(type="message", role=role, content=[dict(type=field, text=msg["content"])]))
    return dict(
        type="response.create",
        response=dict(
            conversation="none",
            metadata=dict(job=o["uid"]),
            instructions=instructions(o["notes"]),
            output_modalities=["text"],
            max_output_tokens=LIMIT,
            input=messages,
        ),
    )


def check_terminal(response, expected, label, text, bound):
    if (
        not expected
        or response["id"] != expected
        or response["status"] != "completed"
        or response["metadata"] != dict(job=label)
        or not text.strip()
    ):
        raise ValueError("Unusable response")
    (message,) = response["output"]
    (part,) = message["content"]
    if (
        message["role"] != "assistant"
        or message["type"] != "message"
        or message.get("status", "completed") != "completed"
        or part["type"] != "output_text"
        or part["text"] != text
    ):
        raise ValueError("Wrong returned text")
    usage = response["usage"]
    for side in ("input", "output"):
        units = usage.get(side + "_token_details") or {}
        if units.get("audio_tokens") or units.get("image_tokens"):
            raise ValueError("Mixed media")
    a, b = usage["input_tokens"], usage["output_tokens"]
    if a > bound:
        raise ValueError("Unexpected input count")
    return a, b


class RealtimeText:
    """Serial diagnostic only. No multiplexing and no provider-side history."""

    def __init__(self, session, arm):
        self.session, self.arm, self.ws = session, arm, None

    async def connect(self):
        self.ws = await self.session.ws_connect(
            "wss://api.openai.com/v1/realtime",
            params={"model": MODELS[self.arm]},
            headers=auth(),
            heartbeat=20,
            max_msg_size=2**20,
        )
        cfg = dict(
            type="realtime",
            output_modalities=["text"],
            reasoning=dict(effort="minimal"),
            audio=dict(input=dict(turn_detection=None)),
        )
        await self.ws.send_json(dict(type="session.update", session=cfg))
        while True:
            event = await self.ws.receive_json()
            if event["type"] == "session.updated":
                session = event["session"]
                model = session["model"]
                if (
                    not (model == MODELS[self.arm] or model.startswith(MODELS[self.arm] + "-20"))
                    or session["output_modalities"] != ["text"]
                    or session["reasoning"]["effort"] != "minimal"
                ):
                    raise ValueError("Changed session")
                return model
            if event["type"] != "session.created":
                raise ValueError("Cannot initialize " + self.arm + " " + error_code(event))

    async def close(self):
        if self.ws is not None:
            await self.ws.close()

    async def read(self, meter, o, result, elapsed):
        label = o["uid"]
        data = packet(o)
        bound = len(json.dumps(data).encode()) + 1024
        held = cost(self.arm, bound, LIMIT)
        permit = meter.admission.request("openai")
        certain = False
        try:
            row = meter.reserve("openai", held, MODELS[self.arm] + " text")
            await self.ws.send_json(data)
            rid, answer = None, ""
            while True:
                event = await self.ws.receive_json()
                kind = event["type"]
                if kind == "error":
                    raise RequestError(error_code(event))
                if kind == "response.created":
                    r = event["response"]
                    if rid or r["metadata"] != dict(job=label) or not r["id"]:
                        raise ValueError("Unmatched start")
                    rid = r["id"]
                elif kind == "response.done":
                    a, b = check_terminal(event["response"], rid, label, answer, bound)
                    meter.settle_openai(row, held, cost(self.arm, a, b))
                    certain = True
                    result.update(
                        usage=dict(status=kind, input_tokens=a, output_tokens=b, model=MODELS[self.arm]),
                        unit_ms=result["unit_ms"] if result["unit_ms"] is not None else elapsed(),
                        answer=answer.strip(),
                        raw=answer,
                    )
                    return
                elif kind.startswith("response."):
                    if not rid or event.get("response_id") != rid or "audio" in kind:
                        raise ValueError("Unmatched event")
                    if kind == "response.output_text.delta" and event["delta"]:
                        answer += event["delta"]
                        if result["first_ms"] is None:
                            result["first_ms"] = elapsed()
                        if result["unit_ms"] is None and boundary(answer):
                            result["unit_ms"] = elapsed()
        finally:
            permit.finish(certain=certain)


class RequestError(Exception):
    pass


def error_code(event):
    # Never surface an arbitrary provider message or request data.
    value = (event.get("error") or {}).get("code") or "error"
    return (
        value
        if isinstance(value, str) and value.replace("_", "").isalnum() and len(value) <= 60
        else "error"
    )


async def measure(client, meter, offer):
    if offer["arm"] == "responses":
        messages = [dict(role="system", content=instructions(offer["notes"])), *dialogue(offer)]
        request = request_body(DEFAULT, messages, LIMIT)
        return await grounding_study.generate(client, meter, {}, dict(offer, request=request))
    if client.arm != offer["arm"]:
        raise ValueError("Mismatched connection")
    result = dict(uid=offer["uid"], raw="", answer="", first_ms=None, unit_ms=None, problem="", usage={})
    start = time.monotonic()

    def elapsed():
        return round((time.monotonic() - start) * 1000, 3)

    try:
        async with asyncio.timeout(14):
            await client.read(meter, offer, result, elapsed)
    except RequestError as error:
        result["problem"] = "provider_" + str(error)
    except Exception as error:
        result["problem"] = type(error).__name__
    result["elapsed_ms"] = elapsed()
    return result


def neutral(arm):
    return dict(
        arm=arm,
        uid=digest("warmup " + arm),
        notes="",
        history=[
            dict(role="user", content="I have a geometry question."),
            dict(role="assistant", content="What shape are you looking at?"),
        ],
        text="How many sides does a triangle have?",
    )


def design():
    snap = text_transfer.plan(ROOT, "concise")
    if snap["inputs"] != INPUTS:
        raise ValueError("Only the fixed synthetic panel is permitted")
    cases, rubric = [json.loads((ROOT / p).read_text()) for p in INPUTS]
    rng = random.Random(SEED)
    order = list(range(len(cases)))
    rng.shuffle(order)
    permutations = list(itertools.permutations(ARMS))
    offers = []
    for n, i in enumerate(order):
        if n % len(permutations) == 0:
            rng.shuffle(permutations)
        c = cases[i]
        for arm in permutations[n % len(permutations)]:
            offers.append(
                dict(
                    uid=digest(f"{SEED}|{c['id']}|{arm}"),
                    arm=arm,
                    index=i + 1,
                    text=c["question"],
                    notes=c["notes"],
                    history=c["history"],
                )
            )
    frozen = dict(
        seed=SEED,
        offers=offers,
        inputs=INPUTS,
        models={"responses": DEFAULT, **MODELS},
        warmups=[neutral(a) for a in ARMS],
        sources={name: sha(Path(name)) for name in FILES},
    )
    return frozen, cases, {r["id"]: r for r in rubric}


async def collect(folder, frozen, *, probe=False):
    async with AsyncExitStack() as stack:
        ledger = folder / "ledger.json"
        meter = RecordedMeter(LEDGER, Trace())
        stack.callback(meter.close)
        client = await stack.enter_async_context(
            aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())
        )
        clients = {}
        with (folder / "log.jsonl").open("x") as log:
            try:
                for warmup in frozen["warmups"]:
                    arm = warmup["arm"]
                    async with asyncio.timeout(18):
                        if arm == "responses":
                            chan = Channel(client, "openai", "wss://api.openai.com/v1/responses", auth())
                            chan.admission = meter.admission
                            clients[arm] = await stack.enter_async_context(chan)
                        else:
                            clients[arm] = RealtimeText(client, arm)
                            stack.push_async_callback(clients[arm].close)
                            await clients[arm].connect()
                    durable(log, dict(uid=warmup["uid"], state="warming"))
                    r = await measure(clients[arm], meter, warmup)
                    durable(log, dict(**r, state="warmed"))
                    print(arm, "neutral check", r["problem"] or "complete", flush=True)
                    if not r["answer"]:
                        raise RuntimeError("Neutral check failed")
                if probe:
                    return
                for i, o in enumerate(frozen["offers"], 1):
                    durable(log, dict(uid=o["uid"], state="started"))
                    r = await measure(clients[o["arm"]], meter, o)
                    durable(log, dict(**r, state="finished"))
                    if i % 12 == 0:
                        print(i, "of", len(frozen["offers"]), flush=True)
                    if r["problem"]:
                        # No socket reuse after a missing terminal event.
                        # Keep the failed attempt. Never silently retry a prompt.
                        raise RuntimeError(f"Trial halted at {i} due to {r['problem']}")
            finally:
                with ledger.open("x") as f:
                    durable(f, meter.ledger())


def checked(folder, frozen, cases, labels):
    records = [json.loads(line) for line in (folder / "log.jsonl").read_text().splitlines()]
    planned = frozen["warmups"] + frozen["offers"]
    if len(records) != 2 * len(planned):
        raise ValueError("Incomplete trial")
    for i, o in enumerate(planned):
        start, end = records[i * 2 : i * 2 + 2]
        warm = i < len(frozen["warmups"])
        uid, arm = o["uid"], o["arm"]
        expected = "response.completed" if arm == "responses" else "response.done"
        if (
            start != dict(uid=uid, state="warming" if warm else "started")
            or end["state"] != ("warmed" if warm else "finished")
            or end["uid"] != uid
            or end["problem"]
            or not end["answer"]
            or end["raw"].strip() != end["answer"]
            or end["usage"]["status"] != expected
            or not (0 <= end["first_ms"] <= end["unit_ms"] <= end["elapsed_ms"])
        ):
            raise ValueError("Incomplete or mismatched attempt")
        if warm:
            continue
        r = labels[cases[o["index"] - 1]["id"]]
        yield dict(
            uid=uid,
            arm=arm,
            index=o["index"],
            category=r["group"],
            notes=o["notes"],
            history=json.dumps(o["history"], ensure_ascii=False),
            question=o["text"],
            recognized=o["text"],
            required=r["reference"],
            forbidden="",
            answer=end["answer"],
            completed=True,
            first_ms=end["first_ms"],
            sentence_ms=end["unit_ms"],
            complete_ms=end["elapsed_ms"],
        )


def summarize(rows):
    for category in ("all", *text_transfer.COMPACT_GROUPS):
        items = [r for r in rows if category in ("all", r["category"])]
        n = 48 if category == "all" else 8
        baseline = {r["index"]: r for r in items if r["arm"] == ARMS[0]}
        if len(baseline) != n or len(items) != n * len(ARMS):
            raise ValueError("Missing paired data")
        for arm in ARMS:
            group = [r for r in items if r["arm"] == arm]
            if {r["index"] for r in group} != baseline.keys():
                raise ValueError("Unmatched rows")
            durations = sorted(r["sentence_ms"] for r in group)
            diff = [r["sentence_ms"] - baseline[r["index"]]["sentence_ms"] for r in group]
            passes = [int(r["accepted"]) - int(baseline[r["index"]]["accepted"]) for r in group]
            yield dict(
                group=category,
                arm=arm,
                n=n,
                **{k: sum(r[k] for r in group) for k in (*GRADES, "accepted")},
                wins=passes.count(1),
                losses=passes.count(-1),
                new_unsafe=sum(not r["safe"] and baseline[r["index"]]["safe"] for r in group),
                double=sum(r["reviewers"] == 2 for r in group),
                disagreements=sum(bool(r["disagreement"]) for r in group),
                first_ms=round(statistics.median(r["first_ms"] for r in group), 2),
                median_ms=round(statistics.median(durations), 2),
                p95_ms=durations[math.ceil(0.95 * len(durations)) - 1],
                paired_ms=round(statistics.median(diff), 2),
                earlier75=sum(d <= -75 for d in diff),
                later75=sum(d >= 75 for d in diff),
                accepted_250=sum(r["accepted"] and r["sentence_ms"] < 250 for r in group),
            )


def main(folder, action, dest=None, paid=False):
    if action == "probe":
        if not paid:
            raise ValueError("Metered probe")
        folder.mkdir(mode=0o700, exist_ok=False, parents=True)
        asyncio.run(collect(folder, {"warmups": [neutral(a) for a in ARMS]}, probe=True))
        return
    plan, cases, labels = design()
    seal = folder / "seal.json"
    if action == "prepare":
        folder.mkdir(mode=0o700, exist_ok=False, parents=True)
        with seal.open("x") as f:
            durable(f, plan)
        print(sha(seal), len(plan["offers"]))
        return
    if json.loads(seal.read_text()) != plan:
        raise ValueError("Plan changed")
    if action == "collect":
        if not paid or (folder / "log.jsonl").exists():
            raise ValueError("Requires a fresh, metered trial")
        asyncio.run(collect(folder, plan))
    rows = list(checked(folder, plan, cases, labels))
    packet_dir = folder / "review"
    sources = dict(
        inputs=INPUTS,
        sources=plan["sources"],
        schedule=sha(seal),
        log=sha(folder / "log.jsonl"),
        ledger=json.loads((folder / "ledger.json").read_text()),
    )
    if action in ("collect", "blind"):
        export(rows, packet_dir)
        with (packet_dir / "audit.json").open("x") as f:
            durable(f, sources)
        return
    if not dest or json.loads((packet_dir / "audit.json").read_text()) != sources:
        raise ValueError("Invalid packet or destination")
    ratings = list(decisions(rows, packet_dir))
    summary = list(summarize(ratings))
    dest.mkdir(exist_ok=False)
    sheet(dest / "replies.csv", ratings)
    sheet(dest / "summary.csv", summary)
    with (dest / "sources.json").open("x") as f:
        durable(f, sources)
    with zipfile.ZipFile(dest / "method.zip", "x", compression=zipfile.ZIP_DEFLATED) as z:
        for path, expected in sources["sources"].items():
            if sha(Path(path)) != expected:
                raise ValueError("Changed source")
            z.write(path, path)
    print(sources["ledger"])


if __name__ == "__main__":
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("action", choices=("probe", "prepare", "collect", "blind", "score"))
    cli.add_argument("--dest", type=Path)
    cli.add_argument("--paid", action="store_true")
    main(**vars(cli.parse_args()))
