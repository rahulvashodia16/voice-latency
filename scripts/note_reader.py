"""Optional offline notes experiment. No service accounts or provider API calls.

TinyRoBERTa SQuAD2 by deepset, ONNX export by ONNX Community, CC BY 4.0.
https://huggingface.co/deepset/tinyroberta-squad2
https://huggingface.co/onnx-community/tinyroberta-squad2-ONNX
https://creativecommons.org/licenses/by/4.0/
"""

import argparse

from scripts.models import ROOT, fetch, verified

REVISION = "7c9f69b7e6228375169a4553bcfa6639152e3a69"
URL = f"https://huggingface.co/onnx-community/tinyroberta-squad2-ONNX/resolve/{REVISION}"
FILES = {
    "tokenizer.json": "7b62d797c95d1563d3467f48daad0eca3e150f2d587e7e687b557c9ef1b25473",
    "onnx/model_int8.onnx": "4db70e7a019e32bf652fb9d30a5c24d18b6949fae2f1dd00d9fe6d43052b77cd",
    "onnx/model.onnx": "58255873e66f7b160ea74632a8270dde1772976cb3888fa0ee09d660191ed8b2",
}
DIRECTORY = ROOT / "notes"


def resources(full=False, download=False):
    files = ["tokenizer.json", "onnx/model.onnx" if full else "onnx/model_int8.onnx"]
    result = []
    for name in files:
        dest = DIRECTORY / name
        digest = FILES[name]
        if len(digest) != 64:
            raise ValueError("Missing digest")
        if download:
            fetch(f"{URL}/{name}", dest, digest)
        if not verified(dest, digest):
            raise RuntimeError("Missing or unverified reader resource " + name)
        result.append(dest)
    return tuple(result)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--full", action="store_true")
    resources(p.parse_args().full, download=True)
    print("Verified reader files.")
