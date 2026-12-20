"""Measure saved checkpoints after the update on validation only, then export the best."""

import json
import sys
from pathlib import Path

from mlx_lm import load
from mlx_lm.tuner.datasets import CacheDataset, ChatDataset
from mlx_lm.tuner.trainer import evaluate
from mlx_lm.tuner.utils import load_adapters

from bench.adapter.export import export


def select(model_dir, data, adapters):
    model, tokenizer = load(str(model_dir))
    examples = [json.loads(line) for line in (data / "valid.jsonl").read_text().splitlines()]
    validation = CacheDataset(ChatDataset(examples, tokenizer, mask_prompt=True))
    longest = max(len(validation[i][0]) for i in range(len(validation)))
    train = json.loads((adapters / "adapter_config.json").read_text())
    limit = train["max_seq_length"]
    if longest > limit:
        raise ValueError("Validation example exceeds the training context")

    def loss():
        model.eval()
        return float(evaluate(model, validation, batch_size=2, num_batches=-1, max_seq_length=limit))

    base = loss()
    print("base", base, flush=True)
    load_adapters(model, adapters)
    scores = {}
    for step in range(train["save_every"], train["iters"] + 1, train["save_every"]):
        path = adapters / f"{step:07d}_adapters.safetensors"
        model.load_weights(str(path), strict=False)
        scores[path.name] = loss()
        print(path.name, scores[path.name], flush=True)
    best = min(scores, key=scores.get)
    (adapters / "validation.json").write_text(
        json.dumps({"base": base, "scores": scores, "selected": best}, indent=2) + "\n"
    )
    export(adapters / best, adapters / "selected.gguf")
    print("Selected", best)


if __name__ == "__main__":
    select(*map(Path, sys.argv[1:]))
