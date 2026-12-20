"""One synthetic Luna Standard POST to the documented India processing endpoint.

Never create a project, follow a redirect, expose a provider response or move
caller audio. Success alone is not a data residency attestation.
"""

import argparse
import asyncio
import json
import math
import os
from contextlib import closing
from pathlib import Path

import aiohttp

from bench.reply_policy import CASES, Trace
from bench.trial import durable, sha
from control.admission import RecordedMeter
from workers.answer import instructions
from workers.cloud import LEDGER
from workers.tiers import DEFAULT, RATES, request_body
from workers.voice_input import auth

URL = "https://in.api.openai.com/v1/responses"


def fees(n, m):
    x, y = RATES["gpt-6-luna"]
    return math.ceil((n * x + m * y) * 1.10)


async def run(out, paid):
    notes, question = CASES[0]
    body = request_body(
        DEFAULT,
        [dict(role="system", content=instructions(notes)), dict(role="user", content=question)],
        64,
    )
    if body["model"] != "gpt-6-luna" or body["service_tier"] != "default" or body["store"]:
        raise ValueError("Unexpected model profile")
    limit = len(json.dumps(body)) + 256
    bound = fees(limit, body["max_output_tokens"])
    print("One synthetic request. Upper estimate in microdollars", bound)
    if not paid:
        return
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    with (out / "plan.json").open("x") as f:
        durable(f, dict(endpoint=URL, body=body, source=sha(Path(__file__)), bound=bound))
    report = dict(status=None, completed=False, failure=None)
    with closing(RecordedMeter(LEDGER, Trace())) as meter:
        lease = meter.admission.request("openai")
        certain = True
        try:
            reservation = meter.reserve("openai", bound, "gpt-6-luna in default")
            async with aiohttp.ClientSession(
                cookie_jar=aiohttp.DummyCookieJar(), timeout=aiohttp.ClientTimeout(total=15)
            ) as client:
                certain = False
                async with client.post(
                    URL, headers=auth(), json=body, allow_redirects=False
                ) as response:
                    report["status"] = response.status
                    data = await response.json()
                    certain = True
                    if (
                        response.status == 200
                        and data.get("model") == body["model"]
                        and data.get("status") == "completed"
                    ):
                        report["completed"] = True
                        usage = data.get("usage") or {}
                        n, m = usage.get("input_tokens"), usage.get("output_tokens")
                        if (
                            type(n) is int
                            and 0 < n <= limit
                            and type(m) is int
                            and 0 < m <= body["max_output_tokens"]
                        ):
                            meter.settle_openai(reservation, bound, fees(n, m))
                    else:
                        error = str(data.get("error", "")).casefold()
                        report["failure"] = (
                            "regional eligibility"
                            if "residen" in error or "region" in error
                            else "request declined"
                        )
        except (
            aiohttp.ClientError,
            OSError,
            ValueError,
            TimeoutError,
            TypeError,
            AttributeError,
        ) as exc:
            report["failure"] = type(exc).__name__
        finally:
            lease.finish(certain=certain)
        report["micros"] = meter.ledger()
        with (out / "result.json").open("x") as f:
            durable(f, report)
        print(report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--paid", action="store_true")
    os.umask(0o077)
    asyncio.run(run(**vars(parser.parse_args())))
