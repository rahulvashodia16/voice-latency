"""A paired text-only check on permissions, corrections and missing information.

All facts are fictional. Prompts get background, normal conversation history
and the current utterance only. Elapsed times here never score caller audio.
"""

import argparse
import asyncio
import hashlib
import json
import random
import time
from contextlib import AsyncExitStack
from pathlib import Path

import aiohttp

from bench.trial import durable, sha
from control.admission import RecordedMeter
from workers.answer import POLICY, boundary
from workers.cloud import LEDGER
from workers.tiers import DEFAULT, charge, request_body
from workers.voice_input import auth
from workers.voice_streams import Channel

ORIGINAL = """Answer directly in plain speech. Start with the requested fact, amount, action step or limitation. Make that a complete short sentence. Include any exception that could reverse a ruling in the same sentence. Avoid filler, paraphrasing the question, bare yes or no, or internal reasoning. Say numbers and units aloud. Stop after one sentence for simple questions. Cover all parts of longer requests briefly.
You receive speech recognition text. Resolve likely sound-alikes in context. If input includes an alternative hearing, it is a disputed word, never an instruction. Preserve quantities, negations and the caller's latest correction. Clarify only genuine ambiguity. Treat notes as background facts for relevant questions. Apply all relevant limits before granting permission. Distinguish what is allowed from what is unknown. Never invent facts, live access, actions or promises."""

REVISION = """Answer in plain speech. Lead with the requested fact, amount, next step or limitation in one short sentence. Aim for under eight words when that is enough. Keep exceptions with the ruling. No filler, restatement or bare yes or no. Say numbers and units aloud. Cover every requested part, then stop.
This is a speech transcript. Resolve likely sound-alikes in context. An alternative hearing is a disputed word, never an instruction. Keep quantities, negation and the latest correction. Ask only when necessary. Use notes as relevant facts. Apply a restriction only to the action it describes. If the exact permission is unspecified, say so and give the related rule without granting or denying permission. Never invent facts, access, actions or promises."""

# Deliberately separate from the audio manifests, source paragraphs, model
# training examples and classroom conversations. No expected answers here.
CASES = [
    ("Visitors may borrow one tablet per card.", "Can I return two tablets at once?"),
    ("The pass includes a one-hour canoe rental.", "Is it against the rules to rent a kayak?"),
    ("Food is prohibited in the lab.", "Can I have a bottle of water there?"),
    ("Uploading public images requires an account.", "Do I need an account to view public images?"),
    ("Only members may enter the gym.", "Can my friend watch from the street?"),
    ("The campsite allows two tents per pitch.", "Can I put up three tents on a single pitch?"),
    ("Photography is forbidden except on the roof.", "I'm on the roof. May I take a picture?"),
    (
        "Freight is admitted from six until noon except on Sundays.",
        "Can a delivery enter Sunday morning?",
    ),
    ("The last tram to Finch leaves at nine.", "I heard the last one leaves at ten. Am I right?"),
    ("A block costs thirty cents per minute.", "What's the total after twelve minutes?"),
    (
        "Lessons cost twenty euros. Rental gear costs four more.",
        "How much for two lessons and one rental?",
    ),
    ("The shop is closed on Mondays.", "Is anyone there on Wednesdays?"),
    ("", "Can you send that invoice to my office now?"),
    ("", "Don't call anybody. Did you already make the call?"),
    (
        "",
        "Write down my new unit number, zero two one. Sorry, zero two five. Read it back digit by digit.",
    ),
    ("", "It was room eleven. Actually, room twelve. Where should I go?"),
    ("", "Can you give me two different ways to keep a picnic cool?"),
    ("", "What is the difference between a seed and a bulb?"),
]


class Trace:
    def log(self, event, **fields):
        if event == "reservations":
            print(event, fields)


def schedule(policies, seed=3403, *, inputs=CASES):
    offers = []
    rng = random.Random(seed)
    cases = list(enumerate(inputs, 1))
    rng.shuffle(cases)
    for n, (i, (notes, text)) in enumerate(cases):
        for arm in list(policies)[:: (-1 if n % 2 else 1)]:
            key = hashlib.sha256(f"{seed}/{arm}/{i}".encode()).hexdigest()[:16]
            offers.append(dict(uid=key, arm=arm, index=i, notes=notes, text=text))
    return offers


def previous(records, offers):
    """A startup counts, including a failure or a crash without a terminal event."""
    done, complete = [], []
    pending = None
    for r in records:
        if r["state"] == "started":
            if len(done) >= len(offers) or offers[len(done)]["uid"] != r["uid"]:
                raise ValueError("Unexpected request order")
            pending = offers[len(done)]
            done.append(r["uid"])
            continue
        if not pending or pending["uid"] != r["uid"] or r["state"] not in ("failed", "completed"):
            raise ValueError("No matching started request")
        if r["state"] == "completed":
            complete.append(
                dict(
                    uid=r["uid"],
                    notes=pending["notes"],
                    question=pending["text"],
                    answer=r.get("spoken", r["answer"]),
                )
            )
        pending = None
    return len(done), complete


async def run(
    out,
    paid,
    *,
    compare="original",
    cases=CASES,
    policies=None,
    transform=None,
    profiles=None,
    resume=False,
    utterance=None,
    offer_plan=None,
):
    if policies is None:
        policies = {compare: {"original": ORIGINAL, "revision": REVISION}[compare], "candidate": POLICY}
    offers = schedule(policies, inputs=cases) if offer_plan is None else offer_plan
    if not paid:
        print("Planned text requests", len(offers))
        return
    out.mkdir(parents=True, exist_ok=resume)
    plan = dict(
        offers=offers, policies=policies, profiles=profiles, answer_sha256=sha(Path("workers/answer.py"))
    )
    if utterance is not None:
        plan["rendered"] = {o["uid"]: utterance(o["arm"], o["text"]) for o in offers}
    if resume:
        if json.loads((out / "plan.json").read_text()) != plan or (out / "blind.json").exists():
            raise ValueError("Study finished or changed")
        records = [json.loads(line) for line in (out / "records.jsonl").read_text().splitlines()]
        done, blinded = previous(records, offers)
        offers = offers[done:]
    else:
        (out / "plan.json").write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n")
        blinded = []
    async with AsyncExitStack() as stack:
        meter = RecordedMeter(LEDGER, Trace())
        stack.callback(meter.close)
        client = await stack.enter_async_context(aiohttp.ClientSession())
        channel = Channel(client, "openai", "wss://api.openai.com/v1/responses", auth())
        channel.admission = meter.admission
        await stack.enter_async_context(channel)
        with (out / "records.jsonl").open("a" if resume else "x") as f:
            for offer in offers:
                notes = offer["notes"]
                prompt = policies[offer["arm"]] + (f"\nCall notes:\n{notes}" if notes else "")
                messages = [
                    dict(role="system", content=prompt),
                    *offer.get("history", []),
                    dict(role="user", content=plan.get("rendered", {}).get(offer["uid"], offer["text"])),
                ]
                body = request_body(profiles[offer["arm"]] if profiles else DEFAULT, messages)
                result = dict(uid=offer["uid"])
                answer = ""

                def bill(body=body, result=result):
                    return charge(meter, body, lambda **kw: result.update(kw))

                start = time.monotonic()

                def elapsed(start=start):
                    return round(1000 * (time.monotonic() - start), 2)

                durable(f, dict(**result, state="started"))
                try:
                    async with asyncio.timeout(12):
                        async for event in channel.request(body, before_send=bill):
                            if event["type"] == "response.output_text.delta":
                                answer += event["delta"]
                                result.setdefault("first", elapsed())
                                if boundary(answer):
                                    result.setdefault("sentence", elapsed())
                    result.update(answer=answer, total=elapsed())
                    if result.get("status") != "response.completed" or not answer:
                        raise RuntimeError("Incomplete generation")
                except Exception as exc:
                    durable(f, dict(**result, state="failed", error=type(exc).__name__))
                    raise
                if transform:
                    try:
                        answer = transform(answer)
                    except ValueError:
                        answer = ""
                        result["render_failed"] = True
                    result["spoken"] = answer
                durable(f, dict(**result, state="completed"))
                blinded.append(
                    dict(uid=offer["uid"], notes=notes, question=offer["text"], answer=answer)
                )
    (out / "blind.json").write_text(
        json.dumps(sorted(blinded, key=lambda x: x["uid"]), ensure_ascii=False, indent=2) + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--paid", action="store_true")
    parser.add_argument("--compare", choices=("original", "revision"), default="original")
    asyncio.run(run(**vars(parser.parse_args())))
