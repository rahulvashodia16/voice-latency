"""Build private macOS speech from a frozen recipe, with isolated audio and blind timing sheets."""

import argparse
import csv
import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
import wave
from array import array
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from workers.vocabulary import read_vocabulary

RATE = 16000
QUOTAS = dict(direct=4, correction=2, confusable=3, quantity=1, polarity=1, time=1)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def now():
    return datetime.now(UTC).isoformat()


def save(path, value):
    with path.open("x", encoding="utf-8") as f:
        f.write(
            value if isinstance(value, str) else json.dumps(value, indent=2, ensure_ascii=False) + "\n"
        )
        f.flush()
        os.fsync(f.fileno())
    path.chmod(0o400)


def recipe(root):
    private = root / "private"
    catalog = root / "catalog.txt"
    lock = json.loads((private / "catalog.lock.json").read_text())
    rules = json.loads((private / "rules.json").read_text())
    terms = set(read_vocabulary(catalog))
    if digest(catalog) != lock["catalog_sha256"] or len(terms) != lock["terms"]:
        raise ValueError("Catalog changed")
    if rules["seed"] != lock["seed"] or rules["setup"] != lock["strategy"]:
        raise ValueError("Replay settings changed")
    with (private / "prompts.psv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="|", strict=True))
    if len({row["sentence"] for row in rows}) != len(rows) or len(rows) != rules["clips"]:
        raise ValueError("Duplicate or missing material")
    if {row["voice"] for row in rows} != set(lock["voices"]):
        raise ValueError("Voice set mismatch")
    for voice in lock["voices"]:
        if Counter(r["group"] for r in rows if r["voice"] == voice) != QUOTAS:
            raise ValueError("Unbalanced groups")
    for row in rows:
        field, old, group, text = (row[k] for k in ("field", "prior", "group", "sentence"))
        if (
            not field
            or field.casefold() not in text.casefold()
            or not text.isprintable()
            or "[[" in text
        ):
            raise ValueError("Invalid prompt")
        if (field in terms) != (group in {"direct", "correction"}):
            raise ValueError("Wrong group")
        if (
            bool(old) != (group == "correction")
            or old
            and (old not in terms or old not in text or text.index(old) >= text.index(field))
        ):
            raise ValueError("Invalid correction")
        names = set(re.findall(r"\w+", text)) & terms
        if names != ({field, old} & terms):
            raise ValueError("Unexpected catalog entity")
    # Fixed permutation independent of the words, voice and future recognition.
    pairs = sorted(
        enumerate(rows), key=lambda p: hashlib.sha256(f"{rules['seed']}/{p[0]}".encode()).digest()
    )
    return rules, [r for _, r in pairs]


def inspect_pcm(path):
    with wave.open(str(path), "rb") as f:
        if (f.getnchannels(), f.getframerate(), f.getsampwidth(), f.getcomptype()) != (
            1,
            RATE,
            2,
            "NONE",
        ):
            raise ValueError("Incorrect PCM encoding")
        frames = f.getnframes()
        data = f.readframes(frames)
    if not RATE // 2 <= frames <= RATE * 15 or len(data) != 2 * frames:
        raise ValueError("Incorrect duration")
    samples = array("h", data)
    if max(samples) < 100 or min(samples) > -100:
        raise ValueError("No active speech")
    return data


def render(target, row, rate, private):
    # No speech text in process arguments and no raw voice metadata in the final WAV.
    with tempfile.TemporaryDirectory(dir=private) as tmp:
        raw = Path(tmp) / "output.wav"
        subprocess.run(
            [
                "/usr/bin/say",
                "-v",
                row["voice"],
                "-r",
                str(rate),
                "-o",
                str(raw),
                "--file-format=WAVE",
                "--data-format=LEI16@16000",
                "-f",
                "-",
            ],
            input=row["sentence"].encode(),
            check=True,
            timeout=120,
            env={name: os.environ[name] for name in ("HOME", "LANG", "PATH") if name in os.environ},
        )
        pcm = inspect_pcm(raw)
        clean = Path(tmp) / "clean.wav"
        with wave.open(str(clean), "wb") as out:
            out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
            out.writeframes(pcm)
        clean.chmod(0o400)
        os.link(clean, target)


def build(root, resume=False):
    os.umask(0o077)
    private, audio, listen = (root / name for name in ("private", "audio", "listen"))
    for folder in (audio, listen):
        folder.mkdir(mode=0o700, exist_ok=True)
    rules, prompts = recipe(root)
    lock = private / "plan.lock.json"
    hashes = {
        name: digest(private / name) for name in ("catalog.lock.json", "rules.json", "prompts.psv")
    }
    hashes["builder"] = digest(Path(__file__))
    if resume:
        if json.loads(lock.read_text())["hashes"] != hashes or (private / "audio.lock.json").exists():
            raise ValueError("Recipe changed or build already sealed")
    else:
        if any(audio.iterdir()) or any(listen.iterdir()):
            raise ValueError("Expected empty output folders")
        save(lock, dict(created=now(), hashes=hashes))
    references, seen = [], set()
    sheet = io.StringIO()
    writer = csv.writer(sheet, lineterminator="\n")
    writer.writerow(["file", "source_sha256", "samples", "end_sample", "notes"])
    for i, row in enumerate(prompts, 1):
        target = audio / f"clip-{i:02d}.wav"
        if not target.exists():
            render(target, row, rules["rate_words_per_minute"], private)
        pcm = inspect_pcm(target)
        key = hashlib.sha256(pcm).hexdigest()
        if key in seen or target.is_symlink():
            raise ValueError("Duplicated or linked clip")
        seen.add(key)
        signature = digest(target)
        references.append(
            dict(**row, file=target.name, source_sha256=signature, pcm=key, samples=len(pcm) // 2)
        )
        writer.writerow([target.name, signature, len(pcm) // 2, "", ""])
        print(i, "of", len(prompts), "verified", flush=True)
    if {p.name for p in audio.iterdir()} != {r["file"] for r in references}:
        raise ValueError("Unexpected audio folder contents")
    ref = private / "reference.json"
    save(ref, references)
    save(listen / "template.csv", sheet.getvalue())
    save(
        private / "audio.lock.json",
        dict(
            created=now(),
            plan_sha256=digest(lock),
            reference_sha256=digest(ref),
            template_sha256=digest(listen / "template.csv"),
            clips=len(references),
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--resume", action="store_true")
    options = parser.parse_args()
    build(options.root, options.resume)
