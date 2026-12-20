"""Sealed, offline text-only test of small writers using the same spoken-answer contract."""

import argparse
import asyncio
import json
import os
import random
import secrets
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path

import aiohttp

from bench import prefill_study as study
from bench.trial import sha
from control.rooms import ROOT, child_env, finish_cleanup, port, terminate
from scripts.compact_models import MANIFEST, specs, validate, weights

ARMS = tuple(specs())
CONTROL = "lfm25"
SOURCES = {
    **study.SOURCES,
    "scripts/compact-models.json": MANIFEST,
    **{
        name: ROOT / name
        for name in (
            "bench/compact_writer.py",
            "scripts/compact_models.py",
            "tests/test_compact_writer.py",
            "results/engineering/development/compact/PROTOCOL.md",
        )
    },
}
SETTINGS = (
    "--no-webui",
    "--host",
    "127.0.0.1",
    "-np",
    "1",
    "-c",
    "8192",
    "-t",
    "4",
    "-ngl",
    "99",
    "--jinja",
    "--reasoning",
    "off",
    "--cache-ram",
    "0",
)


def alias(arm):
    return Path(specs()[arm]["filename"]).stem


def bodies(arm, case):
    # Keep the previous study's messages, ordering, sampling and token limits.
    warm, full = study.requests("base", case)
    for body in (warm, full):
        body["model"] = alias(arm)
        if arm in {"lfm3", "gemma4"}:
            body["chat_template_kwargs"] = {"enable_thinking": False}
    return warm, full


def design(cases, runtime):
    sources = {name: sha(p) for name, p in SOURCES.items()}
    if sources["workers/answer.py"] != study.POLICY_HASH:
        raise ValueError("Changed voice policy")
    order = list(range(1, len(cases) + 1))
    rng = random.Random(study.SEED)
    rng.shuffle(order)
    arms = rng.sample(list(ARMS), len(ARMS))
    offers = []
    for arm in arms:
        for i in order:
            case = cases[i - 1]
            warm, reply = bodies(arm, case)
            offers.append(
                dict(
                    arm=arm,
                    index=i,
                    uid=study.digest(f"compact|{arm}|{study.SEED}|{case['id']}"),
                    prefill_sha256=study.fingerprint(warm),
                    request_sha256=study.fingerprint(reply),
                )
            )
    config = dict(
        runtime=runtime,
        seed=study.SEED,
        arms=arms,
        models=specs(),
        control=CONTROL,
        settings=list(SETTINGS),
        timeout_s=study.TIMEOUT,
        options=study.COMMON,
        prefill_tokens=1,
        output_limit=study.LIMIT,
        reject_internal=True,
    )
    return dict(
        sources=sources,
        inputs=study.INPUTS,
        config=config,
        config_sha256=study.fingerprint(config),
        offers=offers,
        historical_luna_sha256=study.LUNA_HASH,
    )


def verify():
    for arm in ARMS:
        validate(arm)


@asynccontextmanager
async def server(arm):
    executable = shutil.which("llama-server")
    if not executable:
        raise FileNotFoundError("Missing llama-server")
    address = port()
    key = secrets.token_urlsafe(32)
    process = None

    async def launch():
        nonlocal process
        process = await asyncio.create_subprocess_exec(
            executable,
            "-m",
            str(weights(arm)),
            *SETTINGS,
            "-a",
            alias(arm),
            "--port",
            str(address),
            env={**child_env(), "LLAMA_API_KEY": key},
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )

    try:
        await finish_cleanup(launch())
        async with aiohttp.ClientSession(
            base_url=f"http://127.0.0.1:{address}/v1/",
            headers={"Authorization": f"Bearer {key}"},
            trust_env=False,
            cookie_jar=aiohttp.DummyCookieJar(),
            connector=aiohttp.TCPConnector(limit=1),
            timeout=aiohttp.ClientTimeout(total=study.TIMEOUT),
        ) as client:
            async with asyncio.timeout(60):
                while process.returncode is None:
                    try:
                        async with client.get("models", allow_redirects=False) as response:
                            if response.status == 200:
                                models = (await response.json())["data"]
                                if [v.get("id") for v in models] != [alias(arm)]:
                                    raise ValueError("Unexpected local model")
                                break
                            if response.status != 503:
                                raise ValueError("Local service unavailable")
                    except aiohttp.ClientConnectionError:
                        pass
                    await asyncio.sleep(0.1)
                else:
                    raise RuntimeError(f"Local process for {arm} exited before setup")
            # This setup call never includes a measured question, notes or history.
            warm, _ = bodies(arm, {"history": [], "notes": "", "question": ""})
            warm["messages"][0]["content"] = ""
            await study.prime(client, warm)
            yield client
            if process.returncode is not None:
                raise RuntimeError("Local service exited early")
    finally:
        await finish_cleanup(terminate(process))


async def measure(client, arm, case):
    return await study.measure_pair(client, *bodies(arm, case), reject_internal=True)


async def smoke(arm):
    validate(arm)
    started = time.perf_counter()
    async with server(arm) as client:
        ready = time.perf_counter()
        result = study.timing(
            await measure(client, arm, dict(history=[], notes="", question="What is a triangle?"))
        )
    # A failed diagnostic remains visible. No benchmark item is sent here.
    print(
        json.dumps(
            dict(
                model=arm,
                startup_ms=round((ready - started) * 1000, 1),
                **{
                    k: result[k]
                    for k in ("problem", "cache_observed", "sentence_ms", "completed", "answer")
                },
            )
        ),
        flush=True,
    )


def experiment():
    return study.Experiment(design, verify, SOURCES, ARMS, CONTROL, server, measure)


def run(args):
    if args.action == "smoke":
        if args.folder or args.dest or args.seal or args.receipt:
            raise ValueError("Smoke checks are separate from measurement")
        for arm in [args.model] if args.model else ARMS:
            asyncio.run(smoke(arm))
        return
    if not args.folder or args.model:
        raise ValueError("Use a study directory for all models")
    if args.action != "prepare" and sha(args.folder / "seal.json") != args.seal:
        raise ValueError("Plan digest mismatch")
    if args.action in ("blind", "score") and sha(args.folder / "receipt.json") != args.receipt:
        raise ValueError("Evidence digest mismatch")
    study.main(args.folder, args.action, args.dest, experiment=experiment())


if __name__ == "__main__":
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("smoke", "prepare", "collect", "blind", "score"))
    cli.add_argument("folder", type=Path, nargs="?")
    cli.add_argument("--model", choices=ARMS)
    cli.add_argument("--seal")
    cli.add_argument("--receipt")
    cli.add_argument("--dest", type=Path)
    run(cli.parse_args())
