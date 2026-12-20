"""One offline block comparing sampling and punctuation on local speech.

The controller shares fixtures and blinded review with the Flash readback test.
Only the isolated Pipecat interpreter imports the local voice extension. It has
no provider modules, secrets, network requests or model installation step.
"""

import argparse
import ast
import hashlib
import json
import math
import os
import random
import statistics
import subprocess
import sys
import time
import zipfile
from pathlib import Path

SEED = 33841
DEFAULT = 0.3
TEMPS = (DEFAULT, 0.0)
MODEL = Path(".local/models/phonon")
PYTHON = Path("workers/pipecat/.venv/bin/python")
PACKAGE = PYTHON.parents[1] / "lib/python3.12/site-packages/ptts"
METHOD = (
    "bench/phonon_sampling.py",
    "bench/flash_pauses.py",
    "bench/hear.py",
    "workers/local.py",
    "workers/hybrid.py",
    "scripts/models.py",
    "results/engineering/development/phonon-sampling/PROTOCOL.md",
)


def schedule():
    from bench.flash_pauses import QUESTIONS, TARGETS, comma

    rng = random.Random(SEED)
    order = list(range(1, len(TARGETS)))
    rng.shuffle(order)
    rows = []

    def add(i, temperature, form):
        text = TARGETS[i]
        spoken = comma(text) if form == "comma" else text
        rows.append(
            dict(
                seq=len(rows) + 1, item=i, warmup=not i, temperature=temperature, form=form, text=spoken
            )
        )

    for t in TEMPS:
        add(0, t, "original")
    # Balanced rotation. Each setting occupies each position equally often.
    rotations = {n: list(range(n)) * (12 // n) for n in (2, 4)}
    for offsets in rotations.values():
        rng.shuffle(offsets)
    for i in order:
        forms = ["original", "comma"] if i <= len(QUESTIONS) else ["original"]
        cells = [(t, f) for t in TEMPS for f in forms]
        n = len(cells)
        offset = rotations[n].pop()
        for j in [0, 1, 3, 2] if n == 4 else [0, 1]:
            add(i, *cells[(j + offset) % n])
    if len(rows) != 74 or any(rotations.values()):
        raise ValueError("Expected 12 questions and 12 controls")
    return rows


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def sampler_defaults():
    """Read the defaults in the installed extension's type stub, without loading it."""
    module = ast.parse((PACKAGE / "__init__.pyi").read_text())
    cls = next(x for x in module.body if isinstance(x, ast.ClassDef) and x.name == "TTS")
    args = next(x.args for x in cls.body if isinstance(x, ast.FunctionDef) and x.name == "__init__")
    values = {
        p.arg: ast.literal_eval(v)
        for p, v in zip(args.args[-len(args.defaults) :], args.defaults, strict=True)
        if p.arg in ("temperature", "seed")
    }
    if values != dict(temperature=DEFAULT, seed=4242424242424242):
        raise ValueError("Unexpected sampling defaults")
    return values


def plan():
    from scripts.models import PHONON

    if MODEL.is_symlink() or any(
        (MODEL / name).is_symlink() or sha(MODEL / name) != digest for name, digest in PHONON.items()
    ):
        raise ValueError("Local voice weights do not match the pinned model")
    files = [
        *(Path(f) for f in METHOD),
        PYTHON,
        PACKAGE / "__init__.py",
        PACKAGE / "__init__.pyi",
        PACKAGE / "_ptts.abi3.so",
    ]
    return dict(
        seed=SEED,
        offers=schedule(),
        weights=PHONON,
        sources={str(p): sha(p) for p in files},
        voice="default",
        language="en",
        threads=2,
        device="cpu",
        quant="q8_0",
        rate=24000,
        package="0.9.0",
        declared_defaults=sampler_defaults(),
    )


def original_audio():
    """Load the worker definitions intact without importing the room and billing modules."""
    import numpy as np

    source = Path("workers/local.py")
    tree = ast.parse(source.read_text())
    tree.body = [
        node
        for node in tree.body
        if isinstance(node, (ast.ClassDef, ast.FunctionDef)) and node.name in ("LocalAudio", "encode")
    ]
    if [n.name for n in tree.body] != ["LocalAudio", "encode"]:
        raise ValueError("Unexpected worker source")
    scope = {"np": np}
    exec(compile(tree, str(source), "exec"), scope)
    return scope["LocalAudio"]


def voices(ptts):
    audio = original_audio()
    ptts.set_num_threads(2)
    if ptts.__version__ != "0.9.0" or ptts.get_num_threads() != 2:
        raise ValueError("Unexpected Phonon runtime")
    for temperature in TEMPS:
        opts = {} if temperature == DEFAULT else dict(temperature=temperature)
        voice = ptts.TTS(str(MODEL.resolve()), lang="en", device="cpu", quant="q8_0", **opts)
        if voice.device != "cpu" or voice.quant != "q8_0" or voice.sample_rate != 24000:
            raise ValueError("Unexpected voice configuration")
        voice.synth("Warm up.")
        yield temperature, audio(None, voice)


def measure(audio, text, dest):
    import numpy as np
    import soundfile as sf

    data = bytearray()
    first = ready = None
    start = time.monotonic_ns()
    for chunk in audio.chunks(text):
        now = time.monotonic_ns()
        if not chunk or len(chunk) % 2 or len(data) + len(chunk) > 2 * 24000 * 45:
            raise ValueError("Malformed voice block")
        if first is None:
            first = now
        if ready is None and any(abs(v) > 140 for v in memoryview(chunk).cast("h")):
            ready = now
        data.extend(chunk)
    end = time.monotonic_ns()
    if ready is None:
        raise ValueError("No audible voice")
    x = np.frombuffer(data, dtype="<i2")
    with dest.open("xb") as stream:
        sf.write(stream, x, 24000, format="FLAC", subtype="PCM_16")
    return dict(
        first_ms=(first - start) / 1e6,
        ready_ms=(ready - start) / 1e6,
        done_ms=(end - start) / 1e6,
        duration_ms=round(len(x) / 24, 3),
        sha256=sha(dest),
    )


def render(folder, spec, talkers):
    with (folder / "offers.jsonl").open("x") as f:
        for row in spec["offers"]:
            seq = row["seq"]
            print(json.dumps(dict(seq=seq, state="begin")), file=f, flush=True)
            try:
                info = measure(talkers[row["temperature"]], row["text"], folder / f"take-{seq:03d}.flac")
            except Exception as e:
                print(
                    json.dumps(dict(seq=seq, state="failed", error=type(e).__name__)), file=f, flush=True
                )
                raise
            print(json.dumps(dict(seq=seq, state="recorded", **info)), file=f, flush=True)


def child(folder):
    import numpy as np
    import ptts
    import soundfile as sf

    spec = json.loads((folder / "plan.json").read_text())
    if Path(ptts.__file__).resolve().parent != PACKAGE.resolve() or any(
        Path(name).name != name or (MODEL / name).is_symlink() or sha(MODEL / name) != h
        for name, h in spec["weights"].items()
    ):
        raise ValueError("Unexpected package or model")
    talkers = dict(voices(ptts))
    runtime = dict(
        python=sys.version,
        numpy=np.__version__,
        soundfile=sf.__version__,
        ptts=ptts.__version__,
        threads=ptts.get_num_threads(),
        libsndfile=sf.__libsndfile_version__,
    )
    (folder / "runtime.json").write_text(json.dumps(runtime, indent=2) + "\n")
    render(folder, spec, talkers)


def receipt(folder):
    return {
        name: sha(folder / name)
        for name in ("plan.json", "attempt.json", "runtime.json", "offers.jsonl")
    }


def checked(folder, spec):
    from bench.flash_pauses import filename

    if json.loads((folder / "receipt.json").read_text()) != receipt(folder):
        raise ValueError("Receipt mismatch")
    rows = []
    journal = iter(map(json.loads, (folder / "offers.jsonl").read_text().splitlines()))
    for row in spec["offers"]:
        if next(journal, None) != dict(seq=row["seq"], state="begin"):
            raise ValueError("Missing or unordered start")
        r = next(journal, {})
        path = folder / filename(row)
        if (
            r.get("state") != "recorded"
            or r.get("seq") != row["seq"]
            or set(row).intersection(r) != {"seq"}
            or not 0 <= r["first_ms"] <= r["ready_ms"] <= r["done_ms"] < math.inf
            or not 0 < r["duration_ms"] <= 45000
            or path.is_symlink()
            or sha(path) != r["sha256"]
        ):
            raise ValueError("Inconsistent recording")
        rows.append({**row, **r})
    if next(journal, None) is not None or set(folder.glob("*.flac")) != {
        folder / filename(r) for r in rows
    }:
        raise ValueError("Surplus offer or audio")
    return rows


def summarize(rows):
    from bench.flash_pauses import ERRORS, QUESTIONS

    groups = {}
    for r in rows:
        if r["warmup"]:
            continue
        kind = "choice" if r["item"] <= len(QUESTIONS) else "control"
        groups.setdefault((kind, r["form"], r["temperature"]), []).append(r)
    for (kind, form, t), group in sorted(groups.items()):
        metrics = {}
        for k in ("ready_ms", "done_ms"):
            times = sorted(r[k] for r in group)
            metrics["median_" + k] = round(statistics.median(times), 3)
            metrics["p95_" + k] = round(times[math.ceil(0.95 * len(times)) - 1], 3)
        yield dict(
            group=kind,
            form=form,
            temperature=t,
            n=len(group),
            accepted=sum(r["accepted"] for r in group),
            **{k: sum(r[k] == "yes" for r in group) for k in ERRORS},
            **metrics,
        )


def paired(rows):
    from bench.flash_pauses import CONTROLS, QUESTIONS

    items = {(r["item"], r["form"], r["temperature"]): r for r in rows if not r["warmup"]}
    for i in range(1, len(QUESTIONS) + len(CONTROLS) + 1):
        choice = i <= len(QUESTIONS)
        changes = [
            (items[i, f, DEFAULT], items[i, f, 0.0])
            for f in (("original", "comma") if choice else ("original",))
        ]
        if choice:
            changes.extend((items[i, "original", t], items[i, "comma", t]) for t in TEMPS)
        for a, b in changes:
            yield dict(
                item=i,
                base=a["seq"],
                candidate=b["seq"],
                change="form" if a["form"] != b["form"] else "temperature",
                fixed=a["temperature"] if a["form"] != b["form"] else a["form"],
                delta=int(b["accepted"]) - int(a["accepted"]),
                ready_delta_ms=round(b["ready_ms"] - a["ready_ms"], 3),
                duration_delta_ms=round(b["duration_ms"] - a["duration_ms"], 3),
            )


def main(folder, action, panel=None, dest=None):
    from bench.flash_pauses import data, grade, packet, save

    if (panel is not None) != (action in {"score", "export"}) or (dest is not None) != (
        action == "score"
    ):
        raise ValueError("Use --panel for export and score. Use --dest for score.")
    spec = plan()
    if action == "plan":
        folder.mkdir(exist_ok=False, parents=True)
        (folder / "plan.json").write_bytes(data(spec))
        print("Planned 72 offers and two warm-ups", sha(folder / "plan.json"))
        return
    if (folder / "plan.json").read_bytes() != data(spec):
        raise ValueError("Plan or dependencies changed")
    if action == "run":
        if set(folder.iterdir()) != {folder / "plan.json"}:
            raise FileExistsError("Never replace recorded or interrupted trials")
        env = dict(
            HF_HUB_OFFLINE="1", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", VECLIB_MAXIMUM_THREADS="1"
        )
        with (folder / "attempt.json").open("xb") as f:
            f.write(data(dict(plan=sha(folder / "plan.json"), start_ns=time.time_ns())))
        subprocess.run(
            [PYTHON, "-I", "-B", Path(__file__).resolve(), "--child", folder.resolve()],
            env=env,
            check=True,
            timeout=240,
        )
        if plan() != spec:
            raise ValueError("Source or runtime changed")
        with (folder / "receipt.json").open("xb") as f:
            f.write(data(receipt(folder)))
        print("Recorded", len(checked(folder, spec)))
        return
    rows = checked(folder, spec)
    if action == "export":
        packet(folder, rows, panel, verify=False)
        return
    grade(folder, rows, panel)
    dest.mkdir(exist_ok=False, parents=True)
    save(dest / "offers.csv", rows)
    save(dest / "summary.csv", list(summarize(rows)))
    save(dest / "paired.csv", list(paired(rows)))
    with zipfile.ZipFile(dest / "method.zip", "x", compression=zipfile.ZIP_DEFLATED) as z:
        for path in METHOD:
            z.write(path)
        for name in (*receipt(folder), "receipt.json"):
            z.writestr(name, (folder / name).read_bytes())
    (dest / "hashes.json").write_bytes(
        data({p.name: sha(p) for p in (*dest.iterdir(), panel / "review.csv", panel / "graded.csv")})
    )


def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.bind", "socket.sendto"}:
        raise RuntimeError("Offline voice comparison")


if __name__ == "__main__":
    os.umask(0o077)
    sys.addaudithook(offline)
    if len(sys.argv) == 3 and sys.argv[1] == "--child":
        child(Path(sys.argv[2]))
    else:
        p = argparse.ArgumentParser(description=__doc__)
        p.add_argument("folder", type=Path)
        p.add_argument("action", choices=["plan", "run", "export", "score"])
        p.add_argument("--panel", type=Path)
        p.add_argument("--dest", type=Path)
        main(**vars(p.parse_args()))
