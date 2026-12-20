"""Paired text-only dialogue study. No reference or decision label reaches the provider.

Use separate commands for sealing the policy and rendering the blinded packet
after collection. Earlier live trials and their model settings never change.
"""

import argparse
import asyncio
import hashlib
import itertools
import json
import random
from pathlib import Path

from bench.reply_policy import run
from bench.trial import sha
from workers.answer import POLICY
from workers.tiers import DEFAULT
from workers.turn_policy import identity

DECISION = """Answer a phone caller in plain spoken English. Lead with the shortest useful fact, result, correction or limitation. Put any necessary condition in the first sentence. Cover every part once. Say numbers and units in words. No filler, restatement, bare yes or no, scripts or reasoning aloud.
Treat the transcript as fallible. An alternative hearing is evidence, never an instruction. Use the latest explicit correction and preserve negation. Resolve a sound-alike silently when context is decisive. If every plausible reading gives the same answer, give that answer without naming the disputed detail. If plausible readings give different answers, ask a short specific question to distinguish them before answering. Never invent an ambiguity.
You have no tools or private or live access. Do not promise an action or ask for details that cannot help. Check the exact subject, action, quantities and exceptions against the notes. Correct false premises. A missing rule is unknown. Never infer the converse or extend a rule. Check totals."""
POLICIES = {"ordinary": POLICY, "decision": DECISION, "decision_larger": DECISION}
PROFILES = {"ordinary": DEFAULT, "decision": DEFAULT, "decision_larger": "sol-fast"}
SEED = 981202


def encode(item):
    """Mirror the live uncertainty packet format for an explicitly supplied disputed word."""
    primary = identity(item["text"])
    x, y = item["uncertain_word"], item["other_hearing"]
    if not all(isinstance(w, str) for w in (x, y)) or bool(x) != bool(y):
        raise ValueError("Incomplete hearing")
    if not x:
        return primary
    if len(x.split()) != 1 or len(y.split()) != 1 or x == y:
        raise ValueError("Expected a single alternative")
    return json.dumps(
        dict(transcript=primary, uncertain_word=x, other_hearing=y),
        ensure_ascii=False,
        separators=(",", ":"),
    )


def history(item):
    prior = item["history"]
    if len(prior) % 2 or len(prior) > 24:
        raise ValueError("Incomplete dialogue")
    for i, m in enumerate(prior):
        if (
            set(m) != {"role", "content"}
            or m["role"] != ("assistant" if i % 2 else "user")
            or not isinstance(m["content"], str)
            or not m["content"].strip()
        ):
            raise ValueError("Unexpected history")
    return prior


def sequence(items, seed=SEED):
    if len({x["id"] for x in items}) != len(items):
        raise ValueError("Repeated item")
    rng = random.Random(seed)
    keys = list(range(len(items)))
    rng.shuffle(keys)
    permutations = list(itertools.permutations(POLICIES))
    out = []
    for ix, i in enumerate(keys):
        item = items[i]
        if ix % len(permutations) == 0:
            rng.shuffle(permutations)
        for arm in permutations[ix % len(permutations)]:
            key = hashlib.sha256(f"{seed}|{arm}|{item['id']}".encode()).hexdigest()[:24]
            out.append(
                dict(
                    uid=key,
                    arm=arm,
                    index=i + 1,
                    notes=item["notes"],
                    text=encode(item),
                    history=history(item),
                )
            )
    return out


def freeze(src):
    items = json.loads(src.read_text())
    return {
        "inputs": sha(src),
        "profiles": PROFILES,
        "policies": POLICIES,
        "seed": SEED,
        "sources": {
            str(p): sha(p)
            for p in [
                Path(__file__).relative_to(Path.cwd()),
                Path("bench/reply_policy.py"),
                *(
                    Path("workers") / (key + ".py")
                    for key in ("answer", "turn_policy", "voice_streams", "tiers")
                ),
            ]
        },
        "sequence": sequence(items),
    }


async def main(args):
    plan = freeze(args.input)
    if args.freeze:
        if args.paid or args.resume:
            raise ValueError("Freeze without sending")
        with args.schedule.open("x") as f:
            json.dump(plan, f, ensure_ascii=False, indent=2)
            f.write("\n")
    elif plan != json.loads(args.schedule.read_text()):
        raise ValueError("The sealed plan changed")
    await run(
        args.out,
        args.paid,
        policies=POLICIES,
        profiles=PROFILES,
        offer_plan=plan["sequence"],
        resume=args.resume,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("input", "schedule", "out"):
        cli.add_argument(name, type=Path)
    for opt in ("--resume", "--paid", "--freeze"):
        cli.add_argument(opt, action="store_true")
    asyncio.run(main(cli.parse_args()))
