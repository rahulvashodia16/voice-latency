"""Compare standalone local note readers and a metered general cloud control.

Skip labels and example IDs at every inference boundary. Compute the list of
approved outputs before a separate blinded review can see any target text.
"""

import argparse
import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

import aiohttp

from bench.note_reader import READ, Span, policies
from bench.reply_policy import run, schedule
from bench.trial import durable, sha
from control.rooms import Lab, terminate
from workers.answer import POLICY
from workers.turn_policy import identity

SEED = 543102


def load(path, split):
    raw = json.loads(path.read_text())
    if len(raw) != 72 or any(set(r) != {"id", "notes", "question"} for r in raw):
        raise ValueError("Expected questions and notes only")
    if [int(x["id"]) for x in raw] != list(range(1, len(raw) + 1)):
        raise ValueError("Incorrect item order")
    return raw[:36] if split == "development" else raw[36:]


def seal(source, split):
    files = [
        "bench/note_reader.py",
        "bench/note_study.py",
        "bench/note_worker.py",
        "scripts/note_reader.py",
        "bench/reply_policy.py",
        "workers/answer.py",
        "workers/tiers.py",
        "workers/turn_policy.py",
    ]
    inputs = load(source, split)
    return dict(
        source=sha(source),
        split=split,
        hashes={name: sha(Path(name)) for name in files},
        control=schedule(
            {"ordinary": POLICY},
            seed=SEED,
            inputs=[(r["notes"], identity(r["question"])) for r in inputs],
        ),
    )


@asynccontextmanager
async def reader(full):
    proc = await asyncio.create_subprocess_exec(
        ".local/reader/bin/python",
        "-m",
        "bench.note_worker",
        *(["--full"] if full else []),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        env={
            **{k: os.environ[k] for k in ("HOME", "LANG", "PATH", "TMPDIR") if k in os.environ},
            "TOKENIZERS_PARALLELISM": "false",
            "OMP_NUM_THREADS": "1",
            "OPENBLAS_NUM_THREADS": "1",
        },
    )
    try:
        async with asyncio.timeout(45):
            first = await proc.stdout.readline()
            if not first or "ready_ms" not in json.loads(first):
                raise RuntimeError("Local notes process failed to load")
            print("Model startup", first.decode().strip(), flush=True)

        async def ask(notes, question):
            t = time.perf_counter()
            async with asyncio.timeout(6):
                proc.stdin.write(json.dumps([notes, question]).encode() + b"\n")
                await proc.stdin.drain()
                answer = json.loads(await proc.stdout.readline())
            return dict(**answer, elapsed_ms=round((time.perf_counter() - t) * 1000, 3))

        yield ask
    finally:
        if proc.stdin:
            proc.stdin.close()
        await terminate(proc)


@asynccontextmanager
async def local_quote(large=False):
    host = Lab(local=True, interactive=True, large=large)
    try:
        access = await host._start_model(READ)
        async with aiohttp.ClientSession(
            base_url=access["base_url"] + "/",
            headers={"Authorization": "Bearer " + access["api_key"]},
            timeout=aiohttp.ClientTimeout(total=25),
        ) as http:

            async def ask(notes, question):
                messages = [
                    dict(role="system", content=READ),
                    dict(
                        role="user",
                        content=json.dumps(dict(notes=notes, question=question), ensure_ascii=False),
                    ),
                ]
                start = time.perf_counter()
                async with http.post(
                    "chat/completions",
                    json=dict(
                        model=host.local_model,
                        messages=messages,
                        temperature=0,
                        stream=False,
                        max_tokens=40,
                        seed=SEED,
                    ),
                    allow_redirects=False,
                ) as r:
                    if r.status != 200:
                        raise RuntimeError("Local generation failed")
                    item = (await r.json())["choices"][0]
                elapsed = round(1000 * (time.perf_counter() - start), 3)
                complete = item["finish_reason"] == "stop"
                return dict(
                    elapsed_ms=elapsed,
                    model=host.local_model,
                    complete=complete,
                    quote=item["message"]["content"] if complete else "",
                )

            yield ask
    finally:
        await terminate(host.model)
        host.budget.close()


async def local(folder, plan, part):
    ctx = reader(part == "full") if part in {"int8", "full"} else local_quote(part == "large")
    async with ctx as ask:
        with (folder / (part + ".jsonl")).open("x") as stream:
            for offer in plan["control"]:
                response = await ask(offer["notes"], offer["text"])
                durable(stream, dict(uid=offer["uid"], **response))
            print("Completed", part, len(plan["control"]))


def verified(folder, plan, name):
    records = [json.loads(line) for line in (folder / (name + ".jsonl")).read_text().splitlines()]
    if [r["uid"] for r in records] != [o["uid"] for o in plan["control"]]:
        raise ValueError("Changed reader order")
    return records


def combined(folder, plan):
    copies = verified(folder, plan, "int8")
    other = verified(folder, plan, "full")
    quotes = verified(folder, plan, "quote")
    for item, first, second, local in zip(plan["control"], copies, other, quotes, strict=True):
        for label, response in (("int8", first), ("full", second)):
            span = Span(**response["span"]) if response["span"] else None
            notes = item["notes"]
            if span and notes[span.start : span.end] != span.text:
                raise ValueError("Untraceable span")
            proposals = policies(notes, item["text"], span, local["quote"])
            yield dict(
                uid=item["uid"],
                model=label,
                index=item["index"],
                extraction_ms=response["elapsed_ms"],
                generation_ms=local["elapsed_ms"],
                proposals=proposals,
            )


async def main(args):
    plan = seal(args.input, args.split)
    marker = args.folder / "frozen.json"
    if args.action == "seal":
        args.folder.mkdir(exist_ok=False, parents=True)
        with marker.open("x") as f:
            json.dump(plan, f, indent=2)
            f.write("\n")
        print(args.split, len(plan["control"]), sha(marker))
        return
    if json.loads(marker.read_text()) != plan:
        raise ValueError("Changed experiment")
    if args.action == "cloud":
        await run(
            args.folder / "cloud",
            args.paid,
            policies={"ordinary": POLICY},
            offer_plan=plan["control"],
            resume=args.resume,
        )
    elif args.action == "combine":
        data = list(combined(args.folder, plan))
        with (args.folder / "proposals.json").open("x") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
        for mode in ("int8", "full"):
            print(
                mode,
                {
                    k: sum(bool(r["proposals"][k]) for r in data if r["model"] == mode)
                    for k in data[0]["proposals"]
                },
            )
    else:
        await local(args.folder, plan, args.action)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("folder", type=Path)
    p.add_argument("split", choices=["development", "test"])
    p.add_argument("action", choices=["seal", "cloud", "int8", "full", "quote", "combine"])
    p.add_argument("--paid", action="store_true")
    p.add_argument("--resume", action="store_true")
    asyncio.run(main(p.parse_args()))
