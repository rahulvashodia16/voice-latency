"""A small, priced streaming-only pilot to select the shared LLM before evaluation."""

import asyncio
import json
import os
import secrets
import time
from pathlib import Path

import aiohttp

from control.budget import Budget

PROMPT = """You are a receptionist at a fictional appointment desk. Hours are nine AM to five PM. The only free appointment is Thursday at three PM. Use the caller's latest correction. For a vague request with no context, ask which day or time. Confirm a clear acceptance of an earlier offer. Answer directly in English in one short sentence with at most ten words. Start with the actual answer. No greeting or filler. Spell out numbers. Never make a real booking."""

CANDIDATES = ["gpt-4.1-mini", "gpt-4o-mini", "gpt-5.4-nano", "gpt-5-nano"]


async def measure(s, spec, row):
    start = time.monotonic()
    try:
        async with s.post(
            "https://api.openai.com/v1/chat/completions", json=spec, allow_redirects=False
        ) as r:
            row["status"] = r.status
            if r.status == 200:
                async for line in r.content:
                    if not line.startswith(b"data: ") or line.strip().endswith(b"[DONE]"):
                        continue
                    part = json.loads(line[6:])
                    if part.get("model"):
                        row["returned_model"] = part["model"]
                    if part.get("service_tier"):
                        row["returned_tier"] = part["service_tier"]
                    if part.get("usage"):
                        row["tokens"] = part["usage"].get("total_tokens")
                    for choice in part["choices"]:
                        text = choice["delta"].get("content")
                        if text:
                            if not row["text"]:
                                row["first_ms"] = round((time.monotonic() - start) * 1000)
                            row["text"] += text
    except (TimeoutError, aiohttp.ClientError) as error:
        row["error"] = type(error).__name__
    row["total_ms"] = round((time.monotonic() - start) * 1000)


async def main():
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--paid", action="store_true", required=True)
    parser.parse_args()
    budget = Budget(Path(".local/spending.sqlite"))
    out = Path("runs/model-pilot")
    out.mkdir(exist_ok=True, parents=True)
    headers = {"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]}
    async with aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=12)) as s:
        for i, query in enumerate(
            ["When do you close?", "Can I come then?", "Tuesday, sorry, Thursday at three."]
        ):
            for model in CANDIDATES[i:] + CANDIDATES[:i]:
                budget.reserve("pilot-" + secrets.token_hex(8), "chat")
                spec = dict(
                    model=model,
                    stream=True,
                    stream_options={"include_usage": True},
                    store=False,
                    max_completion_tokens=32,
                    messages=[dict(role="system", content=PROMPT), dict(role="user", content=query)],
                )
                if model == "gpt-5.4-nano":
                    spec["reasoning_effort"] = "none"
                elif model == "gpt-5-nano":
                    spec["reasoning_effort"] = "minimal"
                else:
                    spec["temperature"] = 0
                row = dict(
                    prompt=query,
                    model=model,
                    text="",
                    first_ms=None,
                    cold=i == 0 and model == CANDIDATES[0],
                )
                await measure(s, spec, row)
                print(row, flush=True)
                with (out / "samples.jsonl").open("a") as f:
                    print(json.dumps(row), file=f)
    budget.close()


if __name__ == "__main__":
    asyncio.run(main())
