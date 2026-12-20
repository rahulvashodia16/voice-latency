"""Fetch pinned model data for a local call. Only install files after checking their SHA-256."""

import argparse
import hashlib
import shutil
import subprocess
import tarfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1] / ".local/models"
QWEN = "20cb277f0967ace47b0b5d5658e5e494a88937f7378b74b5a266496400938f4c"
QWEN4B = "a9d0a3e1d8c91732a3812becd31f8d4a8ff57414903f226306069f0437e2ac50"
VOICE = "https://huggingface.co/gradium/phonon-31m-en/resolve/92741c5b07d085ff840e26fea8ce43110b87852f"
PHONON = {
    "config.json": "b5d0f88353638370d94035b7d73d7d6577c0554d78f8d7ecfd40490aae39ae85",
    "tokenizer.json": "691a00068fa7b989f2f3e5ae5daa2d1a5bb319f2d5360deafcfb19a8bb6e7936",
    "model.q8.gguf": "a7d9aad2cd6dc66473f24a08bc6d2939030ef4d751ef82349361fbef3272dbae",
    "default-voice.safetensors": "dc537478eaadc1a5257fcda2e3501ab81e14c111a5d95a5838f350db2afd0f1a",
}
ARCHIVE = "sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8"
PARAKEET = {
    "tokens.txt": "450e56bd2f036fe5b6aa821865838cc5aa9d8b0106134ce9a9ba0664abe6cd10",
    "decoder.int8.onnx": "f7c331c5504c2e593c76ed22b728e3f554af6c4a383dde862e719ced08b1da19",
    "encoder.int8.onnx": "0f35509ddeb9b39002fb077d979a9fe74f06eb0bc4dd5c34f512f82e5111d657",
    "joiner.int8.onnx": "bf7dff69e9f2cdbe9943d70da358f38b361c115ba0105bae7e908e0d6ec782f6",
}


def verified(path, digest):
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


def fetch(url, path, digest):
    if verified(path, digest):
        return
    print(f"Downloading {path.name}", flush=True)
    path.parent.mkdir(exist_ok=True, parents=True)
    part = path.with_suffix(path.suffix + ".part")
    subprocess.run(
        [
            "curl",
            "-q",
            "--proto",
            "=https",
            "-fL",
            "--retry",
            "3",
            "-C",
            "-",
            "--connect-timeout",
            "30",
            "--speed-time",
            "60",
            "--speed-limit",
            "1024",
            "--output",
            str(part),
            url,
        ],
        check=True,
    )
    if not verified(part, digest):
        part.unlink()
        raise ValueError(f"Checksum mismatch for {path.name}")
    part.replace(path)


def unpack_recognizer(path, target):
    target.mkdir(exist_ok=True, parents=True)
    remaining = set(PARAKEET)
    with tarfile.open(path, "r|bz2") as tar:
        for member in tar:
            # The upstream archive stores its paths with a leading "./".
            parts = PurePosixPath(member.name).parts
            if len(parts) != 2 or parts[0] != ARCHIVE or parts[1] not in remaining:
                continue
            name = parts[1]
            if not member.isfile():
                raise ValueError("Unexpected archive member")
            tmp = target / (name + ".part")
            with tar.extractfile(member) as source, tmp.open("wb") as dest:
                shutil.copyfileobj(source, dest)
            if not verified(tmp, PARAKEET[name]):
                tmp.unlink()
                raise ValueError(f"Checksum mismatch for {name}")
            tmp.replace(target / name)
            remaining.remove(name)
    if remaining:
        raise ValueError(f"Missing recognizer files {sorted(remaining)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--speech-only", action="store_true", help="Recognize and synthesize locally, skip Qwen")
    mode.add_argument("--large", action="store_true", help="Also install Qwen 3.5 4B")
    args = parser.parse_args()
    if args.large:
        fetch(
            f"https://registry.ollama.ai/v2/library/qwen3.5/blobs/sha256:{QWEN4B}",
            ROOT / "qwen-4b.gguf",
            QWEN4B,
        )
    if not args.speech_only:
        fetch(f"https://registry.ollama.ai/v2/library/qwen3.5/blobs/sha256:{QWEN}", ROOT / "qwen.gguf", QWEN)
    for name, digest in PHONON.items():
        fetch(f"{VOICE}/{name}", ROOT / "phonon" / name, digest)
    target = ROOT / "parakeet"
    if not all(verified(target / name, sha) for name, sha in PARAKEET.items()):
        path = ROOT / "parakeet.tar.bz2"
        fetch(
            f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{ARCHIVE}.tar.bz2",
            path,
            "f628312e9fdf8686374cb01a69425c41732529d540860311f16f37cbc32cfe9b",
        )
        unpack_recognizer(path, target)
        path.unlink()
    print("Verified requested model files.")


if __name__ == "__main__":
    main()
