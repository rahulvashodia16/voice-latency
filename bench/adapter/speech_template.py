"""Use non-reasoning generation for MLX prompt masking, matching the voice server."""

import argparse
import json
from pathlib import Path


def prepare(source, destination, data):
    from mlx_lm.tuner.datasets import ChatDataset
    from mlx_lm.utils import load_tokenizer

    template = source / "chat_template.jinja"
    raw = template.read_text()
    if "enable_thinking" not in raw:
        raise ValueError("Expected Qwen chat template with a thinking switch")
    destination.mkdir(parents=True, exist_ok=False)
    for f in source.iterdir():
        if f.is_file() and f.suffix in {".safetensors", ".json", ".txt"}:
            (destination / f.name).symlink_to(f.resolve())
    # MLX otherwise asks for the start of a reasoning trace on the prompt-only pass.
    # Use a private template so the downloaded weights and tokenizer stay untouched.
    (destination / template.name).write_text("{%- set enable_thinking = false -%}\n" + raw)
    tokenizer = load_tokenizer(destination)
    for part in ("train", "valid"):
        rows = [json.loads(line) for line in (data / f"{part}.jsonl").read_text().splitlines()]
        ds = ChatDataset(rows, tokenizer, mask_prompt=True)
        longest = 0
        for row in rows:
            messages = row["messages"]
            prefix = tokenizer.apply_chat_template(
                messages[:-1], add_generation_prompt=True, return_dict=False
            )
            tokens, offset = ds.process(row)
            if offset != len(prefix) or tokens[:offset] != prefix:
                raise ValueError("Prompt does not align with the start of the target")
            target = tokenizer.decode(tokens[offset:])
            if target != messages[-1]["content"] + "<|im_end|>\n" or len(tokens) > 512:
                raise ValueError(f"Unexpected speech target or example length {len(tokens)}")
            longest = max(longest, len(tokens))
        print(part, len(rows), "verified, longest", longest)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("destination", type=Path)
    cli.add_argument("data", type=Path)
    args = cli.parse_args()
    prepare(args.source, args.destination, args.data)
