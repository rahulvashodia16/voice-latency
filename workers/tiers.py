"""Allow-listed Responses profiles for the cloud voice lab."""

import json
import math
import time

# USD per million short-context tokens, allowing for a 30-minute cache write.
RATES = {"gpt-6-luna": (0.125, 0.5), "gpt-6.2-sol": (2.5, 10), "gpt-6.2-astra": (10, 40)}
DEFAULT = "luna-default"
PROFILES = {
    f"{model.split('-')[-1]}-{tier}": (model, tier)
    for model in RATES
    for tier in ("default", "fast", "ultrafast")
    if not (model == "gpt-6-luna" and tier == "ultrafast")
}


def request_body(profile, messages, limit=256):
    model, tier = PROFILES[profile]
    return dict(
        model=model,
        service_tier=tier,
        input=messages,
        text={"verbosity": "low"},
        store=False,
        reasoning={"effort": "none" if model == "gpt-6-luna" else "low"},
        max_output_tokens=limit,
    )


def charge(meter, body, record):
    model, tier = body["model"], body["service_tier"]
    # Ultrafast promotion expires 2027-03-01 Pacific. Switch early at 00:00 UTC.
    factor = {"default": 1, "fast": 2, "ultrafast": 3 if time.time() < 1803859200 else 6}[tier]
    rate_in, rate_out = RATES[model]
    bound = len(json.dumps(body)) + 256
    if bound > 100_000:
        raise ValueError("Voice input exceeds short-context budget")
    held = math.ceil((bound * rate_in + body["max_output_tokens"] * rate_out) * factor)
    row = meter.reserve("openai", held, f"{model} {tier}")

    def receipt(event):
        response = event.get("response") or {}
        usage = response.get("usage") or {}
        n, m = usage.get("input_tokens"), usage.get("output_tokens")
        if (event["type"] == "response.completed" and response.get("model") == model
                and type(n) is int and 0 < n <= bound
                and type(m) is int and 0 < m <= body["max_output_tokens"]):
            meter.settle_openai(row, held, math.ceil((n * rate_in + m * rate_out) * factor))
        record(
            model=response.get("model"), tier=response.get("service_tier"),
            requested=tier, status=event["type"], input_tokens=n, output_tokens=m,
            reasoning_tokens=(usage.get("output_tokens_details") or {}).get("reasoning_tokens"),
        )

    return receipt
