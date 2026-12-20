"""Pinned ONNX data for private streaming ASR development on this Mac.

Use python -m scripts.streaming_models nemotron zipformer after installing
the isolated wheels. Only data files are downloaded. Never execute model code.
"""

import argparse
import json
import re
from pathlib import Path

from scripts.models import ROOT, fetch, verified

MODELS = json.loads(Path(__file__).with_name("streaming-models.json").read_text())
RUNTIME = ROOT.parent / "streaming-1.13.0"


def files(name):
    model = MODELS[name]
    folder = ROOT / ("streaming-" + name)
    seen = set()
    if not re.fullmatch(r"[0-9a-f]{40}", model["revision"]):
        raise ValueError("Expected pinned revision")
    for filename, info in model["files"].items():
        if not re.fullmatch(
            r"(?:tokens\.txt|(?:encoder|decoder|joiner)[-A-Za-z0-9]*\.int8\.onnx)", filename
        ):
            raise ValueError("Unexpected weight file")
        part = re.split(r"[-.]", filename)[0]
        if part in seen:
            raise ValueError("Duplicate model part")
        seen.add(part)
        local = "tokens.txt" if part == "tokens" else part + ".int8.onnx"
        yield part, filename, folder / local, info
    if seen != {"tokens", "encoder", "decoder", "joiner"}:
        raise ValueError("Incomplete model")


def check(name, *, download=False):
    model = MODELS[name]
    paths = {}
    for part, filename, path, info in files(name):
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError("Refuse linked model")
        if download:
            url = f"https://huggingface.co/{model['repo']}/resolve/{model['revision']}/{filename}"
            fetch(url, path, info["sha256"])
        if not verified(path, info["sha256"]) or path.stat().st_size != info["bytes"]:
            raise ValueError(f"Unverified model file {name}/{part}")
        paths[part] = str(path)
    return paths


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("models", choices=MODELS, nargs="+")
    p.add_argument("--check-only", action="store_true")
    args = p.parse_args()
    for name in args.models:
        check(name, download=not args.check_only)
        print("Verified", name)
