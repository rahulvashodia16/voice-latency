"""Offline PCM endpoint comparison. Run from the repository root in Pipecat's environment."""

# ruff: noqa: E402
# Limit native thread pools before loading numerical libraries.

import argparse
import hashlib
import inspect
import io
import json
import os
import sys
import time
from pathlib import Path

for library in ("OMP", "OPENBLAS", "MKL", "NUMEXPR", "BLIS", "RAYON"):
    os.environ[library + "_NUM_THREADS"] = "1"
os.environ["VECLIB_MAXIMUM_THREADS"] = "1"
os.environ["PIPECAT_SMART_TURN_LOG_DATA"] = "false"

# The root environment supplies scipy, with the same Python and numpy versions.
ROOT = Path.cwd()
PYTHON = f"python{sys.version_info.major}.{sys.version_info.minor}"
sys.path.append(str(ROOT / ".venv" / "lib" / PYTHON / "site-packages"))

import numpy as np
import sherpa_onnx
import soundfile as sf
from loguru import logger
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.silero import SileroVADAnalyzer
from scipy.signal import resample_poly

from bench.scoring import speech_regions
from workers import recognize as worker
from workers.grammar import DirectRequest

if __package__:
    from .turn_delay_report import LEAD, digest, short_row, turn_row, write_rows, write_summary
else:
    from turn_delay_report import LEAD, digest, short_row, turn_row, write_rows, write_summary

GROUPS = {
    **{
        name: Path("bench/callers") / name
        for name in ("pause", "continuation", "transfer", "public", "requests")
    },
    **{
        f"ch{i}_{kind}": Path(f"runs/inputs/challenge-{i}") / kind
        for i in (1, 2)
        for kind in ("clean", "noise")
    },
    "names": Path("runs/inputs/name-pairs-01"),
}
VOICES = ("Daniel", "Sandy (English (UK))", "Flo (English (US))", "Aman (English (India))", "Fred")
NEGATIONS = ("No.", "Never.", "Nope.", "No way.", "Not me.", "Don't.", "Nah.", "Mm-mm.", "Nuh-uh.")
COMMANDS = ("Stop!", "Wait.", "Pause.", "Go!", "Run.", "Mute.", "Move!", "Hush.", "Listen!", "Yes.")


def short_plan():
    # Original developer stimuli occupied slots 8 through 26 in each voice.
    for i, voice in enumerate(VOICES):
        for j, text in enumerate(NEGATIONS + COMMANDS, 8):
            yield dict(
                clip=f"{i:02}_{j:03}.wav",
                voice=voice,
                rate=(148, 181, 205, 165)[(j + i * 3) % 4],
                text=text,
                group="negation" if j < 8 + len(NEGATIONS) else "command",
            )


def make_short(folder):
    import math
    import subprocess
    import tempfile

    folder.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        for item in short_plan():
            file = Path(tmp) / "voice.aiff"
            file.unlink(missing_ok=True)
            subprocess.run(
                ["say", "-v", item["voice"], "-r", str(item["rate"]), "-o", str(file), item["text"]],
                check=True,
                timeout=30,
            )
            x, sr = sf.read(file)
            g = math.gcd(sr, 16000)
            sf.write(
                folder / item["clip"], resample_poly(x, 16000 // g, sr // g), 16000, subtype="PCM_16"
            )


def main_clips():
    for group, folder in GROUPS.items():
        for item in json.loads((folder / "input.json").read_text())["turns"]:
            path = folder / item["file"]
            if path.resolve().parent != folder.resolve() or path.suffix != ".flac":
                raise ValueError("Expected a local source FLAC")
            x, sr = sf.read(path, dtype="float32")
            if x.ndim != 1 or not 0 < item["end_ms"] <= len(x) * 1000 / sr:
                raise ValueError("Invalid mono speech or reference mark")
            pcm = np.rint(32767 * np.clip(resample_poly(x, 16000, sr), -1, 1)).astype("<i2")
            info = dict(
                group=group,
                clip=str(path),
                sha256=digest(path),
                end=LEAD + round(item["end_ms"]),
                text=item["text"],
            )
            yield info, np.pad(pcm, (16 * LEAD, 32000 + (-len(pcm)) % 320))


def short_clips(folder):
    for info in short_plan():
        path = folder / info["clip"]
        pcm, sr = sf.read(path, dtype="int16")
        if sr != 16000 or pcm.ndim != 1:
            raise ValueError("Expected short 16 kHz mono PCM")
        spans = speech_regions(np.pad(pcm, (16 * LEAD, 1600)), 16000)
        info.update(end=spans[-1][1] // 16, sha256=digest(path))
        yield info, np.pad(pcm, (16 * LEAD, 32000))


def with_delay_hook():
    """Compile a private copy of the installed generator with a delay-only tap.

    The ordinary baseline and reviewed option use the unmodified function.
    The two ablations and Smart Turn use this copy. Check a no-op pass against
    the ordinary stream on every clip, and stop if the insertion site changes.
    """
    src = inspect.getsource(worker.recognize)
    anchor = "        if quiet >= delay and not tentative:"
    if src.count(anchor) != 1:
        raise RuntimeError("Review recognizer timing before reusing this probe")
    tap = "        delay = probe(raw.tell() // 32, quiet, proposal, tentative, audio, delay)\n"
    ns = vars(worker).copy()
    exec(compile(src.replace(anchor, tap + anchor), "<offline recognizer tap>", "exec"), ns)
    return ns["recognize"]


class Probe:
    def __init__(self, arm, score):
        self.arm = arm
        self.score = score
        self.key = None
        self.checks = []

    def __call__(self, t, quiet, text, tentative, audio, delay):
        if self.arm in {"blanket", "min3"}:
            if (
                text
                and not tentative
                and delay >= 560
                and (self.arm == "blanket" or len(text.split()) >= 3)
            ):
                return max(delay, 720)
            return delay
        if self.arm != "smart" or tentative or not text or quiet < 96:
            self.key = None
            return delay
        # Only arrived PCM, with no decoder-only right padding. A new acoustic
        # origin or a new proposal invalidates the previous classification.
        key = t - quiet, text
        if key != self.key:
            self.key = key
            p = self.score(np.concatenate(audio[-250:]))
            self.checks.append(dict(q=quiet, p=p, eligible=None))
        check = self.checks[-1]
        if quiet >= delay and check["eligible"] is None:
            check["eligible"] = t
        return max(delay, 1000) if check["p"] <= 0.5 else delay


class Replay:
    def __init__(self, grammar):
        root = ROOT / ".local/models/parakeet"
        self.asr = sherpa_onnx.OfflineRecognizer.from_transducer(
            tokens=str(root / "tokens.txt"),
            encoder=str(root / "encoder.int8.onnx"),
            decoder=str(root / "decoder.int8.onnx"),
            joiner=str(root / "joiner.int8.onnx"),
            model_type="nemo_transducer",
            feature_dim=80,
            num_threads=1,
        )
        self.grammar = grammar
        self.tags = {}
        self.smart = LocalSmartTurnAnalyzerV3(sample_rate=16000, cpu_count=1)
        if self.smart._session.get_providers() != ["CPUExecutionProvider"]:
            raise RuntimeError("Expected on-device CPU execution")
        self.timing = []
        self.hooked = with_delay_hook()

    def score(self, x):
        start = time.perf_counter_ns()
        cpu = time.process_time_ns()
        p = self.smart._predict_endpoint(x)["probability"]
        self.timing.append(
            dict(
                samples=len(x),
                cpu_ms=round((time.process_time_ns() - cpu) / 1e6, 5),
                wall_ms=round((time.perf_counter_ns() - start) / 1e6, 5),
            )
        )
        if not 0 <= p <= 1:
            raise ValueError("Invalid model probability")
        return p

    def direct(self, text):
        if text not in self.tags:
            self.tags[text] = self.grammar(text)
            if self.grammar.child is None:
                raise RuntimeError("Native grammar helper stopped")
        return self.tags[text]

    def decode(self, rec, audio):
        # Save identical repeated calls within this clip only. The hash is
        # computed from the decoder's received window, never the source file.
        key = hashlib.sha256(np.concatenate(audio).tobytes()).digest()
        if key not in self.decoded:
            self.decoded[key] = worker.transcribe(rec, audio)
        return self.decoded[key]

    def begin(self, pcm):
        self.pcm = pcm.tobytes()
        self.decoded = {}
        self.vad = SileroVADAnalyzer()
        self.vad.set_sample_rate(16000)
        self.confidence = []

    def voice_confidence(self, block):
        # All arms read exactly the same contiguous 32 ms microphone blocks.
        i = self.index
        self.index += 1
        if i == len(self.confidence):
            self.confidence.append(self.vad.voice_confidence(block))
        return self.confidence[i]

    def run(self, arm, guard=False):
        self.index = 0
        raw = io.BytesIO(self.pcm)
        gate = Probe(arm, self.score)
        fn = worker.recognize
        if arm not in {"base", "defer"}:
            fn = self.hooked
            fn.__globals__["probe"] = gate
        events = []
        for kind, text in fn(
            raw,
            self.asr,
            self,
            None,
            worker.WAIT_MS["medium"],
            decoder=self.decode,
            recover=True,
            direct=self.direct,
            guard_restarts=guard,
            defer_statements=arm == "defer",
        ):
            events.append(dict(event=kind, text=text, t=raw.tell() // 32))
            if kind in {"start", "end"}:
                gate.key = None
        if self.index != len(self.pcm) // 1024:
            raise ValueError("Input stream did not advance exactly once per block")
        return events, gate.checks

    def pair(self, pcm):
        self.begin(pcm)
        streams = {k: self.run(k)[0] for k in ("base", "defer")}
        if streams["base"] != self.run("noop")[0]:
            raise RuntimeError("Timing tap changed the baseline")
        return streams


def replay(dest, short_dir):
    dest.mkdir(parents=True, exist_ok=False)
    logger.remove()
    with DirectRequest() as grammar:
        test = Replay(grammar)
        turns = []
        for info, pcm in main_clips():
            streams = test.pair(pcm)
            guarded = {k: test.run(k, True)[0] for k in ("base", "defer")}
            streams["smart"], checks = test.run("smart")
            turns.append(turn_row(info, streams, checks, guarded))
            if len(turns) % 20 == 0:
                print("Replayed", len(turns), "recordings", flush=True)
        write_rows(dest / "turns.csv", turns)
        write_rows(dest / "inference.csv", test.timing)
        short = []
        for info, pcm in short_clips(short_dir):
            streams = test.pair(pcm)
            for name in ("blanket", "min3"):
                streams[name] = test.run(name)[0]
            ps = {
                q: test.score(pcm[: (info["end"] + q) * 16].astype("float32") / 32768)
                for q in (160, 240, 400)
            }
            short.append(short_row(info, streams, ps))
        write_rows(dest / "short.csv", short)
    report = write_summary(dest)
    names = ("turns.csv", "short.csv", "summary.json", "inference.csv")
    with (dest / "digests.json").open("x") as f:
        json.dump({k: digest(dest / k) for k in names}, f, sort_keys=True, indent=2)
        print(file=f)
    print(json.dumps(report["turns"]["all"], indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "dest", type=Path, help="New directory for observations or generated short speech"
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--short-dir", type=Path, help="Prepared short development WAV files")
    group.add_argument(
        "--make-short", action="store_true", help="Create short clips with local macOS voices"
    )
    args = parser.parse_args()
    if args.make_short:
        make_short(args.dest)
    else:
        replay(args.dest, args.short_dir)
