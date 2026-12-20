"""Freeze a separate artificial speech panel for the private spelling experiment."""

import argparse
import asyncio
import hashlib
import os
import random
from pathlib import Path

import soundfile as sf

from bench import challenges, hybrid_review, paired, seal, transfer_trial, trial
from bench.hybrid_review import blob, check, read
from scripts.alternate_asr import VERSIONS
from workers.turn_policy import identity
from workers.worded import private_request

STUDY = Path("results/engineering/development/spoken-integers")
VOICES = ("Daniel", "Karen", "Rishi", "Samantha")
FAMILIES = ("arithmetic", "relations", "corrections", "controls")
SEED = 814527
ARMS = ("combined", "worded")


def voices():
    rng = random.Random(SEED)
    result = []
    for _ in FAMILIES:
        group = list(VOICES) * 2
        rng.shuffle(group)
        result.extend(group)
    return result


def inspect_requests(data):
    check(len(data) == 32 and len({r["text"] for r in data}) == 32, "Expected distinct stimuli")
    for i, row in enumerate(data):
        text = row["text"]
        check(
            set(row) == {"id", "family", "text"} and type(row["id"]) is int and row["id"] == i + 1
            and row["family"] == FAMILIES[i // 8] and isinstance(text, str)
            and text and text == text.strip() and text.isprintable() and not text.startswith("-")
            and len(text) <= 500, "Invalid request",
        )


def inspect_keys(keys):
    check(len(keys) == 32, "Missing acceptance criteria")
    for i, row in enumerate(keys):
        check(
            set(row) == {"id", "reference"} and type(row["id"]) is int and row["id"] == i + 1
            and isinstance(row["reference"], str) and row["reference"].strip(), "Invalid reference",
        )


def render(folder, data):
    """Only consume the sealed question file. Scoring labels are bound separately."""
    inspect_requests(data)
    folder.mkdir(parents=True)
    turns = []
    for i, (question, voice) in enumerate(zip(data, voices(), strict=True), 1):
        text = question["text"]
        wave = challenges.speak(text, voice)
        row = challenges.clip(folder, i, text, wave)
        row["sha256"] = trial.sha(folder / row["file"])
        turns.append(row)
    (folder / "input.json").write_bytes(blob(dict(turns=turns)))


def bind(folder, data, keys):
    inspect_requests(data)
    inspect_keys(keys)
    manifest = folder / "input.json"
    raw = read(manifest)
    turns = raw["turns"]
    check(set(raw) == {"turns"} and len(turns) == 32, "Unexpected notes or count")
    refs = []
    for i, (q, t, k) in enumerate(zip(data, turns, keys, strict=True), 1):
        name = f"{i:02d}.flac"
        path = folder / name
        check(
            set(t) == {"text", "file", "end_ms", "sha256"} and t["file"] == name
            and not path.is_symlink() and path.is_file() and t["text"] == q["text"]
            and t["sha256"] == trial.sha(path), "Prompt recording changed",
        )
        info = sf.info(path)
        check(
            info.samplerate == challenges.RATE and info.channels == 1
            and info.format == "FLAC" and info.subtype == "PCM_16"
            and 20 < t["end_ms"] < 1000 * info.duration - 20, "Unexpected recording",
        )
        refs.append(dict(file=name, sha256=t["sha256"], reference=k["reference"]))
    check(len({r["sha256"] for r in refs}) == 32, "Duplicated stimulus")
    return blob(dict(clips=refs))


def validate(plans):
    check(set(plans) == set(ARMS), "Expected both approaches")
    a, b = (plans[arm] for arm in ARMS)
    check(dict(a["settings"], worded=True) == b["settings"] and "worded" not in a["settings"]
          and b["settings"]["worded"] is True, "Wrong contrast")
    check(all(a[k] == b[k] for k in ("manifest", "samples", "sources", "calls")), "Unmatched inputs")
    check(len(a["samples"]) == 32 and a["calls"] == {
        f"{w}-{i:02d}": [i] for w in ("livekit", "pipecat") for i in range(1, 33)
    }, "Incomplete schedule")
    s = a["settings"]
    check(s["strategy"] == "assisted" and s["eagerness"] == "high" and s["pcm"] and s["isolated_input"]
          and s["separate"] and not s["sip"] and s["answer_profile"] == "luna-default"
          and s["preview_asr"] == "v2-retry" and not s["native_end"] and not s["confirmed_only"]
          and not s["text_only"] and s["max_drafts"] is None, "Wrong speech route")
    for k, v in VERSIONS["v2"][1].items():
        check(a["sources"].get(f".local/models/parakeet-v2/{k}") == v, "Missing checkpoint")
    check(a["sources"].get("workers/worded.py"), "Missing private writer rule")


def verify_runtime(data, plan):
    transfer_trial.observed(data, plan)
    check(not data["notes"] and "worded.py" in data["variant"]["implementation"],
          "Incorrect experimental call")
    history = data["events"]
    allowed = bool(plan["settings"].get("worded"))
    seen = set()
    for i, event in enumerate(history):
        kind = event["event"]
        if kind in ("speech_start", "continuation", "endpoint_abandoned"):
            seen.clear()
        elif kind == "private_spelling":
            check(
                allowed and event["request"] == private_request(event["observed"])
                and bool(event["request"]), "Unexplained proposal",
            )
            seen.add(event["request"])
        elif kind == "spelling_selected":
            check(
                allowed and event["request"] in seen and i + 1 < len(history)
                and history[i + 1]["event"] == "selection" and history[i + 1]["hint"] is False
                and identity(history[i + 1]["text"]) == event["request"],
                "Spelling proposed without matching primary",
            )


def describe(row, data):
    events = data["events"]
    guesses = [e for e in events if e["event"] == "private_spelling"]
    uses = [e for e in events if e["event"] == "spelling_selected"]
    end = [e for e in events if e["event"] == "final" and e.get("text")]
    row.update(
        private_spellings=len(guesses), spelling_selections=len(uses),
        text_started=sum(bool(e.get("has_token")) for e in uses),
        spelling_final=bool(len(end) == 1 and uses and identity(end[0]["text"]) == uses[-1]["request"]),
        preview_lost=any(e["event"] in ("preview_unavailable", "preview_disconnected") for e in events),
    )


def design(root, folder, refs):
    cfg = paired.parser().parse_args([
        str(folder / "input.json"), str(root / "calls"), "--arms", *ARMS,
        "--isolated-input", "--strategy", "assisted", "--preview-asr", "v2-retry", "--seed", str(SEED),
    ])
    _, _, body = paired.prepare(cfg)
    validate(body["plans"])
    body["source_sha256"] = seal.digest(seal.assemble(body["plans"]))
    code = hybrid_review.methods([
        STUDY / "PROTOCOL.md", Path("bench/worded_study.py"), Path("bench/challenges.py"),
        *(Path("tests") / f"test_{n}.py" for n in ("worded", "worded_voice", "worded_study")),
    ])
    proof = dict(schedule=body, refs=trial.sha(refs), inputs=trial.sha(folder / "render.json"),
                 method=seal.digest(code))
    return cfg, body, hashlib.sha256(blob(proof)).hexdigest(), code


async def main(args):
    os.umask(0o077)
    folder = args.rendered
    refs = folder / "labels.json"
    check(trial.sha(args.source) == args.source_sha and trial.sha(args.key) == args.key_sha,
          "Unexpected prompt writer or key")
    data = read(args.source)
    keys = read(args.key)
    stamp = dict(
        source=args.source_sha, labels=args.key_sha, voices=voices(), seed=SEED,
        generator=trial.sha(Path("bench/challenges.py")), controller=trial.sha(Path(__file__)),
    )
    if args.command == "render":
        check(not args.paid, "Render is offline")
        inspect_keys(keys)
        render(folder, data)
        refs.write_bytes(bind(folder, data, keys))
        (folder / "render.json").write_bytes(blob(stamp))
        print("Sealed waveforms", trial.sha(folder / "input.json"))
        return
    check(
        args.audio == trial.sha(folder / "input.json") and refs.read_bytes() == bind(folder, data, keys)
        and read(folder / "render.json") == stamp, "Changed binding",
    )
    cfg, body, locked, code = design(args.root, folder, refs)
    args.panel = "spoken-integers"
    await hybrid_review.execute(
        args, cfg, body, locked, code, STUDY / "tables", references=refs, trigger="flux_trigger",
        verify=verify_runtime, extra=describe,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=("render", "plan", "collect", "verify", "audit", "check", "listen", "score"))
    for key in ("root", "rendered", "source", "key"):
        cli.add_argument(key, type=Path)
    for key in ("source-sha", "key-sha", "audio", "lock", "calls", "audits"):
        cli.add_argument("--" + key)
    cli.add_argument("--resume", action="store_true")
    cli.add_argument("--paid", action="store_true")
    cli.add_argument("--destination", type=Path)
    asyncio.run(main(cli.parse_args()))

