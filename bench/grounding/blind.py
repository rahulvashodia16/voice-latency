"""Hide the implementation, instruction, latency and order of collected answer groups.

The five turns of each conversation stay together. Cases and verdicts remain
strictly on the evaluator side of the boundary.
"""

import argparse
import hashlib
import json
from pathlib import Path

from bench.grounding.results import WEIGHTS, hash_file, load
from bench.grounding.study import conversations
from bench.trial import durable


def groups(folder):
    topics = {topic: notes for topic, notes, _ in conversations()}
    anonymous = {}
    keys = {}
    for name in WEIGHTS:
        data = load(folder, name)
        digest = hash_file(folder / (name + ".csv"))
        for offset, item in enumerate(data):
            topic = item["topic"]
            uid = hashlib.sha256(f"ground-v1/{digest}/{offset // 5}".encode()).hexdigest()[:16]
            group = anonymous.setdefault(uid, dict(uid=uid, notes=topics[topic], turns=[]))
            group["turns"].append({k: item[k] for k in ("question", "criterion", "answer", "finish")})
            keys[uid] = name, item["mode"], (offset % 40 // 5) * 5 + 1
    if not len(keys) == 64 or any(len(g["turns"]) != 5 for g in anonymous.values()):
        raise ValueError("Expected eight five-turn conversations in each setting")
    return {k: anonymous[k] for k in sorted(keys)}, keys


def packets(folder, out, parts):
    anon, _ = groups(folder)
    if not 1 <= parts <= len(anon):
        raise ValueError("Invalid packet count")
    out.mkdir(parents=True, exist_ok=False)
    for i in range(parts):
        with (out / f"part-{i + 1}.jsonl").open("x") as stream:
            for group in list(anon.values())[i::parts]:
                durable(stream, group)


def join(folder, out, parts):
    anon, keys = groups(folder)
    ratings = {
        k: dict(sha256=hash_file(folder / (k + ".csv")), original={}, reference={}) for k in WEIGHTS
    }
    for i in range(parts):
        src = out / f"part-{i + 1}.jsonl"
        if [json.loads(row) for row in src.read_text().splitlines()] != list(anon.values())[i::parts]:
            raise ValueError("Blind packet changed")
        verdicts = json.loads((out / f"rated-{i + 1}.json").read_text())
        if verdicts.keys() != set(list(anon)[i::parts]):
            raise ValueError("Verdicts must cover the entire packet")
        for uid, comments in verdicts.items():
            name, mode, number = keys[uid]
            if not isinstance(comments, list):
                raise ValueError("Specify a list of five verdicts")
            for k, (note, row) in enumerate(zip(comments, anon[uid]["turns"], strict=True)):
                if note is None and row["finish"] == "stop":
                    continue
                if not isinstance(note, str) or not note.strip():
                    raise ValueError("A failed or truncated answer needs a reason")
                ratings[name][mode][str(number + k)] = note
    with (folder / "review.json").open("x") as dest:
        json.dump(ratings, dest, indent=2, sort_keys=True, ensure_ascii=False)
        dest.write("\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument("--parts", type=int, default=3)
    cli.add_argument("--join", action="store_true")
    args = cli.parse_args()
    (join if args.join else packets)(args.folder, args.out, args.parts)
