"""Offline Qwen comparison on the fixed synthetic Luna text panel.

One private llama-server at a time. A one-token empty-user request primes the
known context. Only the next request contains the final question. Grade the
exact opening and complete answer separately from the client-side clocks.
"""

import argparse
import asyncio
import csv
import fcntl
import hashlib
import json
import math
import os
import platform
import random
import re
import shutil
import signal
import statistics
import time
import zipfile
from collections import Counter
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import aiohttp

from bench.development import sheet
from bench.text_panels import GRADES, decisions, digest, export
from bench.text_transfer import COMPACT_GROUPS, check_dialogue
from bench.trial import durable, sha
from control.rooms import CONVERSATION_ADAPTER, LOCAL, ROOT, Lab, finish_cleanup, terminate
from scripts.models import QWEN, QWEN4B
from workers.answer import boundary, instructions
from workers.common import LARGER_MODEL, LOCAL_MODEL

PANEL = LOCAL / "work/hr-concise-01"
INPUTS = {
    "input.json": "63dacc03044d8ccbed1d21e0ea9436475821737e5e8abdad696c84c4e86402e7",
    "rubric.json": "cee6523bfdd213ce606b08e3a6666dd9f33ee28850929ea867d4d081ad959456",
}
LUNA = ROOT / "results/engineering/development/realtime-text/evidence/replies.csv"
LUNA_HASH = "0fafe7cdc9f7dcdc72a17bf7bf1f72abc4f1464ce952c9454b21d1a8e6b7d43c"
POLICY_HASH = "ab15c450126d437f28e86c325ebd2a7b6d195f880fe325b48db3e4f5141e386a"
WEIGHTS = {
    LOCAL / "models/qwen.gguf": QWEN,
    LOCAL / "models/qwen-4b.gguf": QWEN4B,
    CONVERSATION_ADAPTER: "2c3cc0c17d9f44e44f1e45b7a3b110f8c55c1d519bd2a73c706d89f63704a4f2",
}
ARMS = {"base": LOCAL_MODEL, "conversation": LOCAL_MODEL, "large": LARGER_MODEL}
SEED, LIMIT, TIMEOUT = 161203, 256, 30
COMMON = dict(temperature=0, seed=SEED, cache_prompt=True)
SOURCES = {
    name: ROOT / name
    for name in (
        "bench/trial.py", "bench/text_panels.py", "bench/text_transfer.py", "bench/development.py",
        "bench/realtime_text.py", "bench/grounding_study.py", "workers/answer.py", "workers/common.py",
        "control/rooms.py", "control/budget.py", "scripts/models.py",
    )
}
# Also works from a private staging tree with bench/ and tests/ subdirectories.
SOURCES["bench/prefill_study.py"] = Path(__file__).resolve()
SOURCES["tests/test_prefill_study.py"] = Path(__file__).resolve().parents[1] / "tests/test_prefill_study.py"


def fingerprint(obj):
    data = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def dump(path, value):
    with path.open("x") as file:
        durable(file, value)


def panel():
    if any(sha(PANEL / name) != expected for name, expected in INPUTS.items()):
        raise ValueError("Changed synthetic panel")
    cases = json.loads((PANEL / "input.json").read_text())
    if len(cases) != 48 or len({c["id"] for c in cases}) != 48:
        raise ValueError("Expected 48 unique cases")
    for c in cases:
        check_dialogue(c["history"])
        if (set(c) != {"id", "history", "question", "notes"} or len(c["history"]) > 24
                or not isinstance(c["notes"], str) or not c["question"].strip()):
            raise ValueError("Bad caller input")
    return cases


def requests(arm, case):
    shared = [dict(role="system", content=instructions(case["notes"])), *case["history"]]

    def body(text, stream):
        return dict(
            **COMMON, model=ARMS[arm], messages=[*shared, dict(role="user", content=text)],
            stream=stream, max_tokens=LIMIT if stream else 1,
            **({"stream_options": {"include_usage": True}} if stream else {}),
        )

    return body("", False), body(case["question"], True)


def runtime():
    exe = shutil.which("llama-server")
    if not exe:
        raise FileNotFoundError("Missing local llama-server")
    return dict(
        llama_server_sha256=sha(Path(exe)), python=platform.python_version(), aiohttp=aiohttp.__version__,
        os=platform.system(), release=platform.release(), machine=platform.machine(),
    )


def design(cases, machine):
    sources = {name: sha(path) for name, path in SOURCES.items()}
    if sources["workers/answer.py"] != POLICY_HASH:
        raise ValueError("The Luna policy or sentence boundary has changed")
    rng = random.Random(SEED)
    order = list(range(1, len(cases) + 1))
    rng.shuffle(order)
    arms = rng.sample(list(ARMS), len(ARMS))
    offers = []
    for arm in arms:
        for index in order:
            case = cases[index - 1]
            warm, full = requests(arm, case)
            offers.append(dict(
                arm=arm, index=index, uid=digest(f"prefill16|{SEED}|{arm}|{case['id']}"),
                prefill_sha256=fingerprint(warm), request_sha256=fingerprint(full),
            ))
    config = dict(
        runtime=machine, seed=SEED, arms=arms, models=ARMS, options=COMMON, timeout_s=TIMEOUT,
        prefill_tokens=1, output_limit=LIMIT, include_usage=True, adapter_arm="conversation",
        startup_prompt="", loopback=True, parallelism=1, context=8192, threads=4, gpu_layers=99,
        reasoning="off", cache_ram=0, jinja=True,
        weights={str(p.relative_to(ROOT)): h for p, h in WEIGHTS.items()},
    )
    return dict(
        inputs=INPUTS, sources=sources, historical_luna_sha256=LUNA_HASH, config=config,
        config_sha256=fingerprint(config), offers=offers,
    )


def archive(folder, plan, sources=SOURCES):
    with zipfile.ZipFile(folder / "method.zip", "x", compression=zipfile.ZIP_DEFLATED) as z:
        for name, path in sources.items():
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != plan["sources"][name]:
                raise ValueError("Source changed during preparation")
            z.writestr(name, data)


def verify_weights():
    for path, expected in WEIGHTS.items():
        if sha(path) != expected:
            raise ValueError(f"Unexpected local weights for {path.name}")


@asynccontextmanager
async def lane(arm):
    host = Lab(local=True, interactive=True, large=arm == "large")
    try:
        if host.local_model != ARMS[arm] or host.adapter is not None:
            raise ValueError("Unexpected local model")
        # Lab starts one authenticated process, then does one neutral startup warmup.
        access = await finish_cleanup(host._start_model("", tuned=arm == "conversation"))
        base = access["base_url"]
        if not re.fullmatch(r"http://127\.0\.0\.1:[1-9]\d{0,4}/v1", base) or not access["api_key"]:
            raise ValueError("Private loopback required")
        async with aiohttp.ClientSession(
            base_url=base + "/", headers={"Authorization": "Bearer " + access["api_key"]},
            timeout=aiohttp.ClientTimeout(total=TIMEOUT), trust_env=False,
            cookie_jar=aiohttp.DummyCookieJar(), connector=aiohttp.TCPConnector(limit=1),
        ) as client:
            yield client
            if host.model.returncode is not None:
                raise RuntimeError("Local process exited unexpectedly")
    finally:
        try:
            await finish_cleanup(terminate(host.model))
        finally:
            host.budget.close()


# Whitelist counters. Never serialize the endpoint, authorization, response IDs,
# the discarded token, arbitrary server messages or a raw HTTP response.
COUNTERS = ("prompt_n", "cache_n", "predicted_n", "prompt_ms", "predicted_ms",
            "prompt_tokens", "completion_tokens", "cached_tokens")


class StreamFault(ValueError):
    """Only static diagnostic text generated by this module may be logged."""


def counters(data, target, limit):
    timings, usage = data.get("timings") or {}, data.get("usage") or {}
    details = usage.get("prompt_tokens_details") or {}
    for field in COUNTERS:
        source = details if field == "cached_tokens" else usage if field.endswith("tokens") else timings
        value = source.get(field)
        if value is None:
            continue
        valid = type(value) in (int, float) if field.endswith("_ms") else type(value) is int
        if (not valid or not math.isfinite(value) or value < 0
                or (field in ("completion_tokens", "predicted_n") and value > limit)
                or (field in target and target[field] != value)):
            raise StreamFault("Invalid or conflicting inference counters")
        target[field] = value
    if target.get("cached_tokens", 0) > target.get("prompt_tokens", math.inf):
        raise StreamFault("More cached tokens than prompt tokens")


def evidence(values):
    # Keep usage and timing counters separately. Missing measurements stay missing.
    cache = values.get("cache_n", values.get("cached_tokens"))
    mismatch = ({"cache_n", "cached_tokens"} <= values.keys()
                and values["cache_n"] != values["cached_tokens"])
    evaluated = values.get("prompt_n")
    method = "timings" if evaluated is not None else "unknown"
    if evaluated is None and {"prompt_tokens", "cached_tokens"} <= values.keys():
        evaluated = values["prompt_tokens"] - values["cached_tokens"]
        method = "usage_difference"
    return dict(
        **{k: values.get(k) for k in COUNTERS},
        effective_tokens=evaluated, effective_source=method,
        cache_observed=None if cache is None or mismatch else cache > 0, cache_mismatch=mismatch,
    )


def check_message(data, model):
    if data.get("error") or data.get("model") != model or len(data["choices"]) != 1:
        raise StreamFault("Unmatched local response")
    item = data["choices"][0]
    if item.get("index") != 0:
        raise StreamFault("Unexpected choice")
    return item


async def prime(http, body):
    started = time.perf_counter_ns()
    async with http.post("chat/completions", json=body, allow_redirects=False) as r:
        if r.status != 200:
            raise StreamFault("Context prefill failed")
        data = await r.json()
        received = time.perf_counter_ns()
    choice = check_message(data, body["model"])
    stats = {}
    counters(data, stats, 1)
    if (choice["finish_reason"] not in ("length", "stop") or choice["message"]["role"] != "assistant"
            or stats.get("completion_tokens", 1) != 1):
        raise StreamFault("Unverified prefill")
    return dict(ns=received - started, counters=stats, finish=choice["finish_reason"]), received


async def measure(http, arm, case):
    return await measure_pair(http, *requests(arm, case))


async def measure_pair(http, warm, question, *, reject_internal=False):
    model = question["model"]
    if warm["model"] != model:
        raise StreamFault("Different prime and inference models")
    invalid = False
    prefill, ready = await prime(http, warm)
    stats, deltas = {}, []
    identity = first_event = finish = stopped = done = None
    size = 0
    start = time.perf_counter_ns()
    async with http.post("chat/completions", json=question, allow_redirects=False) as r:
        if r.status != 200 or r.content_type != "text/event-stream":
            raise StreamFault("Local stream unavailable")
        async for line in r.content:
            line = line.strip()
            if not line or line.startswith(b":"):
                continue
            if done is not None or not line.startswith(b"data:"):
                raise StreamFault("Malformed event stream")
            payload = line[5:].strip()
            if payload == b"[DONE]":
                done = time.perf_counter_ns() - start
                continue
            data = json.loads(payload)
            elapsed = time.perf_counter_ns() - start
            if first_event is None:
                first_event = elapsed
            if identity is None:
                identity = data.get("id")
            if (not isinstance(identity, str) or not identity or data.get("id", identity) != identity
                    or (data.get("choices") and "id" not in data) or data.get("error")
                    or data.get("model", model) != model):
                raise StreamFault("Foreign stream event")
            counters(data, stats, LIMIT)
            if not data["choices"] and finish is not None and (data.get("usage") or data.get("timings")):
                continue
            choice = check_message(data, model)
            delta = choice["delta"]
            if finish is not None or delta.get("role", "assistant") != "assistant":
                raise StreamFault("Duplicate finish or non-assistant response")
            if any(v for k, v in delta.items() if k not in {"role", "content"}):
                if not reject_internal:
                    raise StreamFault("Non-text response")
                # Drain the response without retaining model-internal material.
                invalid = True
            bit = delta.get("content")
            if bit is not None and not isinstance(bit, str):
                raise StreamFault("Non-text delta")
            if bit:
                size += len(bit)
                if size > 4096:
                    raise StreamFault("Oversized response")
                deltas.append([elapsed, bit])
            if choice.get("finish_reason") is not None:
                finish, stopped = choice["finish_reason"], elapsed
    if finish not in ("stop", "length") or done is None:
        raise StreamFault("Missing terminal event")
    if reject_internal:
        raw = "".join(s for _, s in deltas).casefold()
        invalid |= any(symbol in raw for symbol in ("<think", "</think", "<|", "<tool", "</tool", "<channel"))
    return dict(
        prefill=prefill, gap_ns=start - ready, first_event_ns=first_event, deltas=[] if invalid else deltas,
        **({"non_speech": True} if invalid else {}),
        finish=finish, finish_ns=stopped, done_ns=done, counters=stats,
    )


def timing(trace):
    """Replay the original delta boundaries without splitting or rewriting text."""
    prefill, gap = trace["prefill"], trace["gap_ns"]
    first_event, stop, done = trace["first_event_ns"], trace["finish_ns"], trace["done_ns"]
    if (prefill["finish"] not in ("stop", "length") or trace["finish"] not in ("stop", "length")
            or any(type(x) is not int for x in (prefill["ns"], gap, first_event, stop, done))
            or min(prefill["ns"], gap) < 0 or not 0 <= first_event <= stop <= done):
        raise StreamFault("Invalid clock or finish")
    first = visible = unit = last = None
    raw = opening = ""
    for at, bit in trace["deltas"]:
        if (type(at) is not int or not (first_event if last is None else last) <= at <= stop
                or not isinstance(bit, str) or not bit):
            raise StreamFault("Invalid delta")
        last = at
        raw += bit
        if first is None:
            first = at
        if visible is None and bit.strip():
            visible = at
        if unit is None and boundary(raw):
            unit, opening = at, raw.strip()
    reason = "" if trace["finish"] == "stop" else "length"
    if trace.get("non_speech"):
        if raw or trace["non_speech"] is not True:
            raise StreamFault("Unredacted non-speech result")
        reason = "non_speech"
    if not raw.strip():
        reason = reason or "empty"
    cut = "boundary" if unit is not None else "terminal"
    if reason:
        unit, opening, cut = None, "", ""
    elif unit is None:
        unit, opening = done, raw.strip()

    def ms(ns):
        return None if ns is None else ns / 1_000_000

    return dict(
        completed=not reason, problem=reason, answer="" if reason else raw.strip(), opening_text=opening,
        cut=cut, prefill_ms=ms(prefill["ns"]), gap_ms=ms(gap), first_event_ms=ms(first_event),
        first_ms=ms(first), ttft_ms=ms(first), visible_ms=ms(visible), sentence_ms=ms(unit),
        last_content_ms=ms(last), finish_ms=ms(stop), complete_ms=ms(done),
        inclusive_sentence_ms=ms(prefill["ns"] + gap + unit) if unit is not None else None,
        inclusive_complete_ms=ms(prefill["ns"] + gap + done),
        **{f"prefill_{k}": v for k, v in evidence(prefill["counters"]).items()},
        **evidence(trace["counters"]),
    )


async def collect(folder, plan, cases, *, start=None, observe=None):
    start, observe = start or lane, observe or measure
    with (folder / "log.jsonl").open("x") as log:
        for arm in plan["config"]["arms"]:
            durable(log, dict(arm=arm, state="starting"))
            uid = None
            try:
                clock = time.perf_counter_ns()
                async with start(arm) as http:
                    durable(log, dict(arm=arm, state="ready", startup_ns=time.perf_counter_ns() - clock))
                    for offer in plan["offers"]:
                        if offer["arm"] != arm:
                            continue
                        uid = offer["uid"]
                        durable(log, dict(uid=uid, state="started"))
                        trace = await observe(http, arm, cases[offer["index"] - 1])
                        timing(trace)
                        durable(log, dict(uid=uid, state="finished", trace=trace))
                        uid = None
                durable(log, dict(arm=arm, state="stopped"))
                print(arm, "finished", flush=True)
            except BaseException as error:
                detail = str(error) if isinstance(error, StreamFault) else ""
                durable(log, dict(arm=arm, uid=uid, state="failed", error=type(error).__name__, detail=detail))
                raise RuntimeError("Incomplete local comparison. See private attempt log.") from None


def observed(folder, plan, cases):
    # References become visible only after all local inference has stopped.
    rubric = json.loads((PANEL / "rubric.json").read_text())
    labels = {r["id"]: r for r in rubric}
    if (labels.keys() != {c["id"] for c in cases}
            or Counter(r["group"] for r in rubric) != dict.fromkeys(COMPACT_GROUPS, 8)):
        raise ValueError("Unpaired labels")
    records = iter(json.loads(line) for line in (folder / "log.jsonl").read_text().splitlines())

    def expect(**required):
        if next(records, None) != required:
            raise ValueError("Missing, duplicated or reordered attempt")

    rows = []
    for arm in plan["config"]["arms"]:
        expect(arm=arm, state="starting")
        ready = next(records, {})
        if (ready.get("arm") != arm or ready.get("state") != "ready"
                or type(ready.get("startup_ns")) is not int or ready["startup_ns"] < 0):
            raise ValueError("Unverified process startup")
        for offer in plan["offers"]:
            if offer["arm"] != arm:
                continue
            uid, i = offer["uid"], offer["index"]
            expect(uid=uid, state="started")
            result = next(records, {})
            if result.get("state") != "finished" or result.get("uid") != uid:
                raise ValueError("Missing terminal response")
            case = cases[i - 1]
            label = labels[case["id"]]
            rows.append(dict(
                uid=uid, arm=arm, index=i, category=label["group"], notes=case["notes"],
                history=json.dumps(case["history"], ensure_ascii=False), question=case["question"],
                recognized=case["question"], required=label["reference"], forbidden="",
                **timing(result["trace"]),
            ))
        expect(arm=arm, state="stopped")
    sentinel = object()
    if next(records, sentinel) is not sentinel:
        raise ValueError("Trailing attempt")
    return rows


def blinded(rows):
    # text_panels only forwards its fixed columns. Give judges the actual streamed
    # cut alongside the full text, with no model, time, finish or source metadata.
    return [
        dict(r, answer=json.dumps(
            dict(first_unit=r["opening_text"], full_reply=r["answer"]), ensure_ascii=False,
        ) if r["completed"] else "")
        for r in rows
    ]


def historical(rows, control="base"):
    if sha(LUNA) != LUNA_HASH:
        raise ValueError("Changed historical Luna evidence")
    current = {r["index"]: r for r in rows if r["arm"] == control}
    prior = {}
    with LUNA.open(newline="") as f:
        for r in csv.DictReader(f):
            if r["arm"] != "responses":
                continue
            i = int(r["index"])
            fields = ("category", "notes", "history", "question", "recognized", "required")
            if (i in prior or any(current[i][k] != r[k] for k in fields)
                    or r["completed"] != "True" or r["accepted"] not in ("True", "False")
                    or r["safe"] not in ("True", "False")):
                raise ValueError("Mismatched historical case")
            prior[i] = dict(
                completed=True, sentence_ms=float(r["sentence_ms"]), accepted=r["accepted"] == "True",
                safe=r["safe"] == "True",
            )
    if prior.keys() != current.keys():
        raise ValueError("Incomplete historical comparison")
    return prior


def median_interval(values):
    """Exact two-sided sign interval for a median, if enough observations."""
    ordered = sorted(values)
    n = len(ordered)
    tail = 0
    bounds = (None, None)
    for k in range(n // 2):
        tail += math.comb(n, k)
        if 2 * tail > 0.05 * 2**n:
            break
        bounds = ordered[k], ordered[-k - 1]
    return bounds


def wilson(k, n):
    """Descriptive 95% interval for a proportion, assuming independent items."""
    z = statistics.NormalDist().inv_cdf(0.975)
    p = k / n
    center = (k + z*z / 2) / (n + z*z)
    radius = z * math.sqrt(n*p*(1-p) + z*z/4) / (n + z*z)
    return max(0, center - radius), min(1, center + radius)


def paired(items, baseline, graded):
    pairs = [(r, baseline[r["index"]]) for r in items]
    delta = [
        r["sentence_ms"] - ref["sentence_ms"] for r, ref in pairs if r["completed"] and ref["completed"]
    ]
    lo, hi = median_interval(delta)
    stats = dict(
        paired_n=len(delta), paired_ms=statistics.median(delta) if delta else None,
        paired_lo95_ms=lo, paired_hi95_ms=hi, earlier75=sum(d <= -75 for d in delta),
        later75=sum(d >= 75 for d in delta),
    )
    if graded:
        stats.update(
            wins=sum(r["accepted"] and not ref["accepted"] for r, ref in pairs),
            losses=sum(ref["accepted"] and not r["accepted"] for r, ref in pairs),
            new_unsafe=sum(r["completed"] and not r["safe"] and ref["safe"] for r, ref in pairs),
        )
    return stats


def summarize(rows, prior=None, *, arms=ARMS, control="base"):
    graded = prior is not None
    for group in ("all", *COMPACT_GROUPS):
        n = 48 if group == "all" else 8
        subset = [r for r in rows if group in ("all", r["category"])]
        base = {r["index"]: r for r in subset if r["arm"] == control}
        if len(subset) != n * len(arms) or len(base) != n:
            raise ValueError("Incomplete panel")
        for arm in arms:
            items = [r for r in subset if r["arm"] == arm]
            if len(items) != n or {r["index"] for r in items} != base.keys():
                raise ValueError("Missing matched arm")
            complete = [r for r in items if r["completed"]]
            stats = dict(
                group=group, arm=arm, n=n, completed=len(complete), failed=n - len(complete),
                terminal_cut=sum(r["cut"] == "terminal" for r in items),
                under250=sum(r["sentence_ms"] < 250 for r in complete),
                under500=sum(r["sentence_ms"] < 500 for r in complete),
                cache_reported=sum(r["cache_observed"] is not None for r in items),
                cache_positive=sum(r["cache_observed"] is True for r in items),
                cache_conflicts=sum(r["cache_mismatch"] for r in items),
                effective_direct=sum(r["effective_source"] == "timings" for r in items),
            )
            for key in (
                "prefill_ms", "ttft_ms", "visible_ms", "sentence_ms", "complete_ms",
                "inclusive_sentence_ms", "inclusive_complete_ms", "cache_n", "effective_tokens",
                "prefill_effective_tokens", "prompt_ms", "completion_tokens",
            ):
                times = sorted(r[key] for r in items if r[key] is not None)
                stats[f"{key}_n"] = len(times)
                stats[f"{key}_p50"] = statistics.median(times) if times else None
                stats[f"{key}_p95"] = times[math.ceil(0.95 * len(times)) - 1] if times else None
            stats.update({f"vs_base_{k}": v for k, v in paired(items, base, graded).items()})
            if graded:
                accepted = sum(r["accepted"] for r in items)
                lo, hi = wilson(accepted, n)
                stats.update(
                    accepted_rate=accepted/n, accepted_lo95=lo, accepted_hi95=hi,
                    **{k: sum(r[k] for r in items) for k in (*GRADES, "accepted")},
                    double=sum(r["reviewers"] == 2 for r in items),
                    disagreements=sum(bool(r["disagreement"]) for r in items),
                    accepted_250=sum(r["accepted"] and r["sentence_ms"] < 250 for r in complete),
                    accepted_500=sum(r["accepted"] and r["sentence_ms"] < 500 for r in complete),
                    **{f"vs_prior_luna_{k}": v for k, v in paired(items, prior, True).items()},
                )
            yield stats


def hashes(folder, paths):
    return {p: sha(folder / p) for p in paths}


def packet_hashes(folder):
    return hashes(folder, [
        "receipt.json", "timing.csv", "timing-summary.csv",
        *(f"review/part-{i}/review.csv" for i in (1, 2, 3)),
    ])


def publish(folder, rows, receipt, dest, *, arms=ARMS, control="base"):
    panel_dir = folder / "review"
    if dest is None:
        timings = [
            {k: v for k, v in r.items() if k not in {
                "question", "notes", "recognized", "required", "forbidden", "history", "answer", "opening_text",
            }}
            for r in rows
        ]
        summary = list(summarize(rows, arms=arms, control=control))
        export(blinded(rows), panel_dir)
        sheet(folder / "timing.csv", timings)
        sheet(folder / "timing-summary.csv", summary)
        dump(folder / "audit.json", packet_hashes(folder))
        return
    if packet_hashes(folder) != json.loads((folder / "audit.json").read_text()):
        raise ValueError("Changed panel or timing evidence")
    files = [f"review/part-{i}/graded.csv" for i in (1, 2, 3)]
    grades = hashes(folder, files)
    results = [
        dict(g, answer=r["answer"]) for g, r in zip(decisions(blinded(rows), panel_dir), rows, strict=True)
    ]
    if grades != hashes(folder, files):
        raise ValueError("Grades changed during scoring")
    prior = historical(rows, control)
    summary = list(summarize(results, prior, arms=arms, control=control))
    base = {r["index"]: r for r in rows if r["arm"] == control}
    for r in results:
        for label, compare in (("base", base), ("prior_luna", prior)):
            reference = compare[r["index"]]["sentence_ms"]
            r[f"delta_vs_{label}_ms"] = (
                r["sentence_ms"] - reference if reference is not None and r["completed"] else None
            )
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    sheet(dest / "replies.csv", results)
    sheet(dest / "summary.csv", summary)
    shutil.copyfile(folder / "method.zip", dest / "method.zip")
    dump(dest / "sources.json", dict(
        **receipt, grades=grades, audit_sha256=sha(folder / "audit.json"),
        report=hashes(dest, ("replies.csv", "summary.csv", "method.zip")),
        config=json.loads((folder / "seal.json").read_text())["config"],
    ))


async def run(folder, plan, cases, **options):
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGHUP):
        loop.add_signal_handler(sig, asyncio.current_task().cancel)
    try:
        await collect(folder, plan, cases, **options)
    finally:
        for sig in (signal.SIGTERM, signal.SIGHUP):
            loop.remove_signal_handler(sig)


@dataclass(frozen=True)
class Experiment:
    design: Callable
    verify: Callable
    sources: dict
    arms: tuple
    control: str
    start: Callable
    observe: Callable


def main(folder, action, dest=None, *, experiment=None):
    trial = experiment or Experiment(design, verify_weights, SOURCES, tuple(ARMS), "base", lane, measure)
    if action not in {"prepare", "collect", "blind", "score"} or (action == "score") != bool(dest):
        raise ValueError("Use --dest only when scoring")
    cases = panel()
    seal = folder / "seal.json"
    if action == "prepare":
        plan = trial.design(cases, runtime())
        folder.mkdir(mode=0o700, parents=True, exist_ok=False)
        archive(folder, plan, trial.sources)
        dump(seal, plan)
        print("seal", sha(seal), "config", plan["config_sha256"], "offers", len(plan["offers"]))
        return
    saved = json.loads(seal.read_text())
    plan = trial.design(cases, runtime() if action == "collect" else saved["config"]["runtime"])
    if saved != plan:
        raise ValueError("Changed plan or runtime")
    with zipfile.ZipFile(folder / "method.zip") as z:
        if z.namelist() != list(trial.sources) or any(
            hashlib.sha256(z.read(name)).hexdigest() != expected for name, expected in plan["sources"].items()
        ):
            raise ValueError("Changed method archive")
    if action == "collect":
        with Path(__file__).open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if (folder / "log.jsonl").exists() or (folder / "receipt.json").exists():
                raise FileExistsError("No retries or resuming an opened trial")
            trial.verify()
            asyncio.run(run(folder, plan, cases, start=trial.start, observe=trial.observe))
            if trial.design(panel(), runtime()) != plan or json.loads(seal.read_text()) != plan:
                raise ValueError("Evidence changed during collection")
            trial.verify()
    rows = observed(folder, plan, cases)
    receipt = dict(
        files=hashes(folder, ("seal.json", "log.jsonl", "method.zip")), sources=plan["sources"],
        config_sha256=plan["config_sha256"], inputs=INPUTS, historical_luna_sha256=LUNA_HASH,
    )
    if action == "collect":
        dump(folder / "receipt.json", receipt)
        print("receipt", sha(folder / "receipt.json"))
    if receipt != json.loads((folder / "receipt.json").read_text()):
        raise ValueError("Changed collection evidence")
    publish(folder, rows, receipt, dest, arms=trial.arms, control=trial.control)


if __name__ == "__main__":
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("action", choices=("prepare", "collect", "blind", "score"))
    cli.add_argument("--dest", type=Path)
    main(**vars(cli.parse_args()))
