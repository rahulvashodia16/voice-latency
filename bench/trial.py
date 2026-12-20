"""Offline call plan and append-only attempt log. No provider credentials or worker inputs."""

import hashlib
import json
import os
import shutil
from pathlib import Path
from time import time_ns

from control.rooms import CONVERSATION_ADAPTER, ROOT


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def code_paths(settings):
    paths = [
        *(ROOT / "workers").glob("*.py"),
        *(ROOT / "control").glob("*.py"),
        *(ROOT / "workers/livekit").glob("*.py"),
        *(ROOT / "workers/pipecat").glob("*.py"),
        *(ROOT / "client/dist").glob("**/*"),
        *(ROOT / "bench" / f for f in ("device.py", "trial.py", "scoring.py", "sip.py", "network.py")),
        ROOT / ".local/bin/livekit-server",
    ]
    if settings.get("spoken_controls"):
        paths.append(ROOT / "workers/controls.txt")
        paths.extend((ROOT / ".local/models/spoken-controls").glob("*"))
    if settings.get("resolve_disputes"):
        paths.extend(ROOT / "workers/lexicon" / name for name in ("english.tsv", "LICENSE"))
    if settings.get("sip"):
        suffix = "-pcm" if settings.get("pcm") else "-short" if settings.get("short_buffer") else ""
        paths.append(ROOT / f".local/bin/sip-loopback{suffix}")
    if settings["strategy"] in {"hybrid", "hybrid-v2", "assisted", "local-voice"}:
        primary_v2 = settings["strategy"] == "hybrid-v2"
        preview_v2 = (
            settings["strategy"] in {"assisted", "local-voice"}
            and (settings.get("preview_asr") or "").split("-")[0] == "v2"
        )
        model = "parakeet-v2" if primary_v2 or preview_v2 else "parakeet"
        paths.extend((ROOT / ".local/models" / model).glob("*"))
    if settings["strategy"] in {"hybrid", "hybrid-v2", "local-voice"}:
        paths.extend((ROOT / ".local/models/phonon").glob("*"))
    if settings.get("local"):
        for model in ("phonon", "parakeet"):
            paths.extend((ROOT / ".local/models" / model).glob("*"))
        paths.append(ROOT / ".local/models" / ("qwen-4b.gguf" if settings["large"] else "qwen.gguf"))
        if settings.get("eagerness") in {"direct", "direct-guarded"}:
            paths.extend((ROOT / ".local/bin/voice-turn-tags", ROOT / "workers/turn_tags.swift"))
    return sorted({p for p in paths if p.is_file()})


def freeze(args, scenario):
    """Hash the complete denominator at the controller boundary, before admission."""
    settings = {
        k: getattr(args, k, None)
        for k in (
            "strategy",
            "pcm",
            "sip",
            "short_buffer",
            "isolated_input",
            "preview_asr",
            "eagerness",
            "separate",
            "only",
            "worker",
            "impairment",
            "seed",
            "native_end",
            "text_only",
            "confirmed_only",
            "max_drafts",
        )
    }
    if getattr(args, "direct_values", False):
        settings["direct_values"] = True
    if getattr(args, "complete_voice", False):
        settings["complete_voice"] = True
    if getattr(args, "clarify_missed", False):
        settings["clarify_missed"] = True
    if getattr(args, "verify_missed", False):
        settings["verify_missed"] = True
    if getattr(args, "recover_speech", False):
        settings["recover_speech"] = True
    if getattr(args, "guard_last_word", False):
        settings["guard_last_word"] = True
    if getattr(args, "clarify_ambiguity", False):
        settings["clarify_ambiguity"] = True
    if getattr(args, "worded", False):
        settings["worded"] = True
    if getattr(args,"join_previews",False):
        settings["join_previews"] = True
    if getattr(args,"spoken_controls",False):
        settings["spoken_controls"] = True
    if getattr(args,"resolve_disputes",False):
        settings["resolve_disputes"] = True
    if getattr(args, "cloud", True):
        settings["answer_profile"] = os.getenv("VOICE_ANSWER_PROFILE", "luna-default")
    else:
        adapter = CONVERSATION_ADAPTER if args.tuned else args.adapter
        server = shutil.which("llama-server")
        settings.update(
            local=True,
            strategy="local",
            large=args.large,
            concise=args.concise,
            tuned=args.tuned,
            adapter_sha256=sha(adapter) if adapter else None,
            server_sha256=sha(Path(server)) if server else None,
        )
    sources = {p.relative_to(ROOT).as_posix(): sha(p) for p in code_paths(settings)}
    samples = {row["file"]: sha(args.input.parent / row["file"]) for row in scenario["turns"]}
    count = len(scenario["turns"])
    if not count or len(args.worker) != len(set(args.worker)):
        raise ValueError("Use one or more clips and unique workers")
    if args.only is not None and (not args.separate or not 1 <= args.only <= count):
        raise ValueError("--only requires an existing single turn and --separate")
    calls = {}
    for worker in args.worker:
        if args.separate:
            for i in range(1, count + 1):
                if args.only is None or i == args.only:
                    calls[f"{worker}-{i:02d}"] = [i]
        else:
            calls[worker] = list(range(1, count + 1))
    return dict(
        schema=1,
        calls=calls,
        settings=settings,
        sources=sources,
        samples=samples,
        manifest=sha(args.input),
    )


def durable(file, data):
    file.write(json.dumps(data, ensure_ascii=False, sort_keys=True) + "\n")
    file.flush()
    os.fsync(file.fileno())


class Journal:
    """A crash leaves the offered attempts in plan.json and any in-progress entry intact."""

    def __init__(self, args, scenario):
        self.previous_misses = set()
        pending = {}
        self.path = args.out / ".trial"
        self.path.mkdir(exist_ok=args.resume)
        plan = self.path / "plan.json"
        body = freeze(args, scenario)
        if plan.exists():
            if not args.resume or json.loads(plan.read_text()) != body:
                raise ValueError("Incompatible source, input or setting. Use a new run directory.")
            _, previous = load_plan(args.out)
            if any(e["state"] == "inputs_changed" for e in previous):
                raise ValueError("Cannot resume after changed inputs")
            for label in body["calls"]:
                saved = [e for e in previous if e["state"] == "recorded" and e["label"] == label]
                output = args.out / (label + ".json")
                audio = output.with_suffix(".flac")
                if not saved:
                    if any(e["state"] == "started" and e["label"] == label for e in previous):
                        self.previous_misses.add(label)
                    present = {p.suffix: sha(p) for p in (output, audio) if p.is_file()}
                    sealed = [
                        e["files"]
                        for e in previous
                        if e["state"] == "incomplete_files" and e["label"] == label
                    ]
                    if sealed and sealed != [present]:
                        raise ValueError(f"Changed incomplete recording for {label}")
                    if present and not sealed:
                        if label not in self.previous_misses:
                            raise ValueError(f"Unregistered recording for {label}")
                        # A process can die after writing the audio but before
                        # committing the pair. Keep these files as a failed
                        # attempt, never as a recording or a retry candidate.
                        pending[label] = present
                elif (
                    len(saved) != 1
                    or not output.is_file()
                    or not audio.is_file()
                    or sha(output) != saved[0]["record_sha256"]
                    or sha(audio) != saved[0]["audio_sha256"]
                ):
                    raise ValueError(f"Changed recording for {label}")
        else:
            if args.resume and any(args.out.glob("*.json")):
                raise ValueError("Cannot adopt existing recordings without their original trial plan")
            with plan.open("x") as f:
                durable(f, body)
        self.digest = sha(plan)
        self.events = self.path / "attempts.jsonl"
        for label, files in pending.items():
            self.label = label
            self.mark("incomplete_files", files=files)
        self.label = None
        self.mark("resume" if args.resume else "planned")

    def mark(self, state, **extra):
        with self.events.open("a") as f:
            durable(
                f,
                dict(
                    stamp_ns=time_ns(),
                    plan_sha256=self.digest,
                    label=self.label,
                    host_load=list(os.getloadavg()),
                    processors=os.cpu_count(),
                    state=state,
                    **extra,
                ),
            )

    def begin(self, label):
        self.label = label
        self.mark("started")

    def saved(self, output):
        self.mark("recorded", record_sha256=sha(output), audio_sha256=sha(output.with_suffix(".flac")))
        self.label = None

    def failed(self, exc):
        if self.label:
            missing = (self.path.parent / (self.label + s) for s in (".json", ".flac"))
            files = {p.suffix: sha(p) for p in missing if p.is_file()}
            if files:
                self.mark("incomplete_files", files=files)
        self.mark("failed" if self.label else "interrupted", kind=type(exc).__name__)
        self.label = None


def load_plan(path):
    plan = path / ".trial" / "plan.json"
    attempts = [
        json.loads(line) for line in (path / ".trial" / "attempts.jsonl").read_text().splitlines()
    ]
    digest = sha(plan)
    if not attempts or any(a["plan_sha256"] != digest for a in attempts):
        raise ValueError("Changed trial plan")
    return json.loads(plan.read_text()), attempts
