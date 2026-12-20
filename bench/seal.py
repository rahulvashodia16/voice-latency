"""Allow-listed source bundle for a scheduled trial. Never scan the user's home or secrets.

The archive contains implementation files only. Model weights, local binaries,
recordings and input digests are separately identified in the frozen plan.
"""

import hashlib
import io
import zipfile
from pathlib import Path

from control.rooms import ROOT

BENCH = """__init__ annotations browser cloud_review device fixtures hear heldout listening
network outcomes paired panels peer phone run scoring seal sip speakers study_guard study_report trial"""
OTHER = (
    "client/index.html",
    "client/tsconfig.json",
    "client/package.json",
    "client/package-lock.json",
    "client/public/duplex.js",
    "requirements.in",
    "requirements.lock",
    "pyproject.toml",
    "workers/turn_tags.swift",
    "workers/controls.txt",
    "scripts/spoken_controls.py",
    "workers/lexicon/english.tsv",
    "workers/lexicon/LICENSE",
    "scripts/soundalikes.py",
    "scripts/setup.sh",
    "scripts/build_sip.sh",
    "scripts/build_short_sip.sh",
    "scripts/pcm_input.go.inc",
    "scripts/models.py",
    "scripts/alternate_asr.py",
    "scripts/local-requirements.txt",
    "bench/sqa5-digests.json",
    "results/engineering/PROTOCOL.md",
    "results/engineering/ELIGIBILITY.md",
)


def paths(root):
    yield from (root / name for name in OTHER)
    yield from (root / "bench" / (name + ".py") for name in BENCH.split())
    for sub in ["workers", "control", "workers/livekit", "workers/pipecat"]:
        yield from (root / sub).glob("*.py")
        if sub.startswith("workers/"):
            yield from (root / sub / ("requirements." + suffix) for suffix in ["lock", "in"])
    for folder, extensions in [("src", {".ts", ".css"}), ("dist", {".js", ".css", ".html"})]:
        for p in (root / "client" / folder).rglob("*"):
            if p.suffix in extensions:
                yield p


def contents(root=ROOT):
    for path in sorted(set(paths(root))):
        local = path.relative_to(root)
        if (
            path.resolve() != root.resolve() / local
            or any(s.startswith(".") for s in local.parts)
            or path.name.startswith("._")
            or path.stat().st_size > 8_000_000
        ):
            raise ValueError(f"Not a distributable source file: {local}")
        yield local.as_posix(), path.read_bytes()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def assemble(plans, *, root=ROOT):
    out = io.BytesIO()
    seen = {}
    with zipfile.ZipFile(out, "w") as z:
        for rel, data in contents(root):
            seen[rel] = digest(data)
            entry = zipfile.ZipInfo(rel, (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (0o100755 if Path(rel).suffix == ".sh" else 0o100644) << 16
            z.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED)
    for plan in plans.values():
        for name, expected in plan["sources"].items():
            if not name.startswith(".local/") and seen.get(name) != expected:
                raise ValueError(f"Source absent or changed before trial: {name}")
    return out.getvalue()


def verify(folder, schedule):
    file = folder / "source.zip"
    if digest(file.read_bytes()) != schedule["source_sha256"]:
        raise ValueError("Source archive does not match the original schedule")
    with zipfile.ZipFile(file) as archive:
        for plan in schedule["plans"].values():
            for name, expected in plan["sources"].items():
                if not name.startswith(".local/") and digest(archive.read(name)) != expected:
                    raise ValueError("Archived implementation changed")
        for key, expected in schedule["driver"].items():
            if digest(archive.read("bench/" + key)) != expected:
                raise ValueError("Archived driver changed")


def verify_evaluator(folder, *, root=ROOT):
    """Require the same scoring code for collection, packet export and adjudication."""
    modules = (
        "cloud_review", "device", "listening", "network", "outcomes", "panels",
        "scoring", "seal", "study_guard", "study_report", "trial",
    )
    files = [f"bench/{name}.py" for name in modules] + ["workers/cloud.py", "workers/tiers.py"]
    with zipfile.ZipFile(folder / "source.zip") as archive:
        for rel in files:
            if archive.read(rel) != (root / rel).read_bytes():
                raise ValueError(f"Use the archived evaluator to score this study: {rel}")

