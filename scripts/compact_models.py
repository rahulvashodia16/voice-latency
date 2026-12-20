"""Download only the pinned text-only GGUF data for the offline writer comparison."""

import argparse
import json
import os
from pathlib import Path

from scripts.models import ROOT, fetch, verified

MANIFEST = Path(__file__).with_name("compact-models.json")
DIGEST = "8248b71e08883523497a86714d518ed024a919202df265b6578aea037e4ad537"
MODELS = ROOT / "compact-writers"


def specs():
    if not verified(MANIFEST, DIGEST):
        raise ValueError("Unrecognized model data list")
    return json.loads(MANIFEST.read_text())


def weights(name):
    return MODELS / specs()[name]["filename"]


def validate(name):
    model = specs()[name]
    path = weights(name)
    if (
        not path.is_file()
        or path.is_symlink()
        or path.stat().st_size != model["size"]
        or not verified(path, model["sha256"])
    ):
        raise ValueError(f"Missing or unverified writer data for {name}")


def retrieve(name):
    model = specs()[name]
    url = f"https://huggingface.co/{model['repo']}/resolve/{model['revision']}/{model['filename']}"
    target = weights(name)
    if target.is_symlink() or target.with_suffix(".gguf.part").is_symlink():
        raise ValueError("Expected ordinary files")
    fetch(url, target, model["sha256"])
    validate(name)
    print(name, model["sha256"], flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("models", nargs="+", choices=list(specs()))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    for name in args.models:
        (validate if args.verify else retrieve)(name)
