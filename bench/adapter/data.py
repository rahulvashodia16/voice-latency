"""Prepare separate training and development files. No test input, caller audio or provider data."""

import argparse
import csv
import json
from pathlib import Path

from workers.common import LOCAL_DELIVERY, instructions


def prepare(output):
    with Path(__file__).with_name("examples.psv").open() as f:
        rows = list(csv.DictReader(f, delimiter="|"))
    if len({r["caller"] for r in rows}) != len(rows):
        raise ValueError("Duplicate example")
    output.mkdir(exist_ok=False, parents=True)
    for split in ["train", "valid"]:
        examples = []
        for row in rows:
            if row["split"] == split:
                messages = [
                    dict(role="system", content=instructions("local", row["background"])),
                    dict(role="user", content=row["caller"]),
                    dict(role="assistant", content=row["assistant"]),
                ]
                examples.append(json.dumps(dict(messages=messages)))
        (output / (split + ".jsonl")).write_text("\n".join(examples) + "\n")
        print(split, len(examples))


def dialogue_examples():
    """Split whole conversations. Only supervise the last answer of each prefix."""
    seen = set()
    text = Path(__file__).with_name("dialogues.txt").read_text()
    for block in text.strip().split("\n\n"):
        header, *turns = block.splitlines()
        split, name, notes = header.split("|")
        if split not in {"train", "valid"} or name in seen or len(turns) != 6:
            raise ValueError(f"Check conversation {name}")
        seen.add(name)
        history = [dict(role="system", content=instructions("local", notes) + LOCAL_DELIVERY)]
        for turn in turns:
            question, reply = turn.split("|")
            history.append(dict(role="user", content=question))
            history.append(dict(role="assistant", content=reply))
            yield split, name, history.copy()


def prepare_conversations(output):
    output.mkdir(exist_ok=False, parents=True)
    data = list(dialogue_examples())
    for split in ["train", "valid"]:
        records = [json.dumps(dict(messages=history)) for part, _, history in data if part == split]
        (output / f"{split}.jsonl").write_text("\n".join(records) + "\n")
        print(split, len(records))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--conversations", action="store_true")
    args = parser.parse_args()
    (prepare_conversations if args.conversations else prepare)(args.out)
