"""Optional pinned 0.6B Parakeet ONNX checkpoints for receiver-side experiments.

Run with python -m scripts.alternate_asr v2 [v3]. Does not alter the default model.
"""

import argparse

from scripts.models import ROOT, fetch

VERSIONS = {
    "v2": (
        "84b478d541cdbf0c296a7ab5f1e20a6f8f998114",
        {
            "tokens.txt": "ec182b70dd42113aff6c5372c75cac58c952443eb22322f57bbd7f53977d497d",
            "decoder.int8.onnx": "4d097bae3bac5c96018d5293ba39f1b657296102b142affda40378f38b020f41",
            "joiner.int8.onnx": "77a29f3e5ac7d37074e0af465391b80f314015d5b97f0f90c6c7767f1d56f428",
            "encoder.int8.onnx": "92a10bd9c23936ea0566c29f963bc57c2a5df4261b6a8921c39abea66557ca8b",
        },
    ),
    "v3": (
        "47ae16ffe8296c615b38407145d645adf5f9e8c0",
        {
            "tokens.txt": "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d",
            "decoder.int8.onnx": "0222a86147299d4dee90edf95b6d13827edb42ad8b7c9cf0b2582f030937c0b5",
            "joiner.int8.onnx": "cbd02f3696e9944970111fb439d9c3fd365a80374565f13f2b9c7007d253fc98",
            "encoder.int8.onnx": "269c3819b33395c9a85b68afa6378d76cb52ccb2f38cb9e657285c23e0a1ebe8",
        },
    ),
}


def download(version):
    revision, files = VERSIONS[version]
    repo = f"csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-{version}-int8"
    for file, sha in files.items():
        fetch(
            f"https://huggingface.co/{repo}/resolve/{revision}/{file}",
            ROOT / ("parakeet-" + version) / file,
            sha,
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("versions", choices=VERSIONS, nargs="+")
    for version in p.parse_args().versions:
        download(version)
        print("Verified", version)
