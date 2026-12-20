"""Rebuild the private ASR tables using the original sources in a temporary directory.

From the repository root run .venv/bin/python -BI results/engineering/preview/streaming/recheck.py
The full private runs, corpora, model files and original wheels must still be on this machine.
"""

import hashlib
import io
import sys
import tempfile
import zipfile
from contextlib import chdir
from pathlib import Path

HERE = Path(__file__).resolve().parent
ARCHIVES = {
    "source.zip": "5284c7d7bd773641d44d418e418233a90b4384c0422e11ac0f0c4932abf2219a",
    "support.zip": "6a2f98928d643665c7c33e6893d19fea631e36ed0dfadbe156b8cbf3c8cac770",
}


def restore(root, target):
    for name, digest in ARCHIVES.items():
        data = (HERE / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Different source archive {name}")
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for member in z.namelist():
                path = target / member
                if not path.resolve().is_relative_to(target):
                    raise ValueError("Unexpected source path")
                path.parent.mkdir(exist_ok=True, parents=True)
                with path.open("xb") as f:
                    f.write(z.read(member))
    for rel in (
        "bench/callers", "runs", "workers/pipecat/.venv", ".local/models", ".local/streaming-1.13.0",
    ):
        link = target / rel
        link.parent.mkdir(exist_ok=True, parents=True)
        link.symlink_to(root / rel, target_is_directory=True)


def recheck(tables, runs=()):
    if not sys.flags.isolated or not sys.dont_write_bytecode:
        raise ValueError("Run in isolation using python -BI")
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp).resolve()
        restore(Path.cwd(), target)
        with chdir(target):
            sys.path.insert(0, str(target))
            from bench import stream_audit as audit

            sys.addaudithook(audit.replay.offline)
            evidence = audit.audit(tables, runs, check=True)
            print("Rechecked", evidence["attempts"], "attempts of", evidence["scheduled"])


if __name__ == "__main__":
    recheck(HERE / "tables")
