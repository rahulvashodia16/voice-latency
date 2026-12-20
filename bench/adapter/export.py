"""Convert the MLX Qwen 3.5 feed-forward adapter only, without merging model weights."""

import json
import re
import sys
from pathlib import Path

import gguf
import numpy as np
from safetensors.numpy import load_file


def export(src, dst):
    cfg = json.loads((src.parent / "adapter_config.json").read_text())
    params = cfg["lora_parameters"]
    weights = load_file(str(src))
    if len(weights) != cfg["num_layers"] * 6:
        raise ValueError("Unexpected number of LoRA tensors")
    out = gguf.GGUFWriter(str(dst), "qwen35")
    out.add_type("adapter")
    out.add_string("adapter.type", "lora")
    # MLX adds scale * (x @ A @ B). llama.cpp uses alpha / rank.
    out.add_float32("adapter.lora.alpha", params["rank"] * params["scale"])
    for key, matrix in sorted(weights.items()):
        match = re.fullmatch(
            r"(?:language_model\.)?model\.layers\.(\d+)\.mlp\.(gate|up|down)_proj\.(lora_[ab])", key
        )
        if not match or not np.isfinite(matrix).all():
            raise ValueError(f"Unexpected adapter tensor {key}")
        layer, op, kind = match.groups()
        label = f"blk.{layer}.ffn_{op}.weight.{kind}"
        out.add_tensor(label, np.ascontiguousarray(matrix.T, dtype=np.float32))
    out.write_header_to_file()
    out.write_kv_data_to_file()
    out.write_tensors_to_file()
    out.close()


if __name__ == "__main__":
    export(Path(sys.argv[1]), Path(sys.argv[2]))
