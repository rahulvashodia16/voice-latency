"""Interleave six streaming chat configurations on the development prompts."""

import argparse
import asyncio
import json
import os
import random
import secrets

import aiohttp

from bench.fixtures import FIXTURES
from bench.model_pilot import measure
from bench.run import OUT
from bench.scoring import answer_ok, unsupported
from bench.stats import group, quantile
from control.budget import Budget
from control.rooms import LOCAL
from workers.common import CHAT_MODEL, PROMPT
from workers.quick import BRIEF, COMPACT

VARIANTS = [
    (CHAT_MODEL, "original", "auto"),
    (CHAT_MODEL, "brief", "auto"),
    ("gpt-4.1-nano", "brief", "auto"),
    ("gpt-5.4-nano", "brief", "auto"),
    ("gpt-5.4-mini", "brief", "auto"),
    (CHAT_MODEL, "brief", "priority"),
]


def requests(stage="race"):
    variants = {
        "race": VARIANTS,
        "compact": [(CHAT_MODEL, "compact", "priority")],
        "paired": [
            (CHAT_MODEL, "original", "auto"),
            (CHAT_MODEL, "compact", "auto"),
            (CHAT_MODEL, "compact", "priority"),
        ],
    }[stage]
    rng = random.Random(20261218)
    fixtures = json.loads((FIXTURES / "index.json").read_text())
    keys = [k for k in fixtures if k.startswith("test-" if stage == "paired" else "dev-")]
    rng.shuffle(keys)
    for i, key in enumerate(keys):
        f = fixtures[key]
        if not i % len(variants):
            order = rng.sample(variants, len(variants))
        for model, prompt, tier in order:
            instructions = {"original": PROMPT, "brief": BRIEF, "compact": COMPACT}
            messages = [dict(role="system", content=instructions[prompt])]
            if f["history"]:
                messages.append(dict(role="assistant", content=f["history"]))
            messages.append(dict(role="user", content=f["text"]))
            opts = {"reasoning_effort": "none"} if model.startswith("gpt-5") else {"temperature": 0}
            spec = dict(
                model=model,
                service_tier=tier,
                stream=True,
                store=False,
                messages=messages,
                max_completion_tokens=32,
                stream_options={"include_usage": True},
                **opts,
            )
            yield dict(clip_id=key, goal=f["goal"], model=model, prompt=prompt, tier=tier), spec
        order = order[1:] + order[:1]


def report(rows):
    for key, items in group(rows, "model", "prompt", "tier").items():
        times = [x["first_ms"] for x in items]
        yield dict(
            model=key[0],
            prompt=key[1],
            tier=key[2],
            attempts=len(items),
            answered=sum(t is not None for t in times),
            clean=sum(x["clean"] for x in items),
            priority_returned=sum(x.get("returned_tier") == "priority" for x in items),
            response_chars=sum(len(x["text"]) for x in items),
            p50_ms=quantile(times),
            p95_ms=quantile(times, 95),
            complete_p50_ms=quantile([x["total_ms"] for x in items if x["first_ms"] is not None]),
        )


async def run(stage):
    root = OUT / ("model-" + stage)
    root.mkdir(exist_ok=True, parents=True)
    path = root / "samples.jsonl"
    budget = Budget(LOCAL / "spending.sqlite")
    rows = [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
    headers = {"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]}
    try:
        async with aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=12)) as s:
            async with s.get(
                "https://api.openai.com/v1/models/" + CHAT_MODEL, allow_redirects=False
            ) as r:
                if r.status != 200:
                    raise RuntimeError("OpenAI preflight failed")
                await r.read()
            for i, (row, spec) in enumerate(requests(stage)):
                if i < len(rows):
                    if any(rows[i][k] != v for k, v in row.items()):
                        raise ValueError("Schedule changed")
                    continue
                budget.reserve("chat-" + secrets.token_hex(8), "chat")
                row.update(text="", first_ms=None)
                await measure(s, spec, row)
                goal, text = row["goal"], row["text"]
                row["clean"] = answer_ok(goal, text) and not unsupported(goal, text)
                print(i + 1, row["model"], row.get("status"), row["first_ms"], row["clean"])
                with path.open("a") as f:
                    print(json.dumps(row), file=f)
                rows.append(row)
                if len(rows) >= 6 and not any(r["first_ms"] for r in rows[-6:]):
                    raise RuntimeError("Six missing streams. Inspect configuration.")
    finally:
        budget.close()
    for row in report(rows):
        print(row)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--paid", action="store_true", required=True)
    cli.add_argument("--stage", choices=["race", "compact", "paired"], default="race")
    asyncio.run(run(cli.parse_args().stage))
