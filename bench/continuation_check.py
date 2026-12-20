"""Offline development check for continuations hidden by a repeated transcript.

Use workers/pipecat/.venv/bin/python -B -m bench.continuation_check OUT.
Two local Parakeet models read each clean prefix, then matched PCM windows
ending 1.6 seconds later. Each prefix read stands in for an earlier final.
No provider, live release, caller end mark, or latency claim is involved.

Summary columns count rows within each model and waveform condition.
Same words compares the same model across time. Cross-model counts use
the other model's prefix as the proposed earlier transcript. Negative
windows repeat two correction regions at different levels and gaps.
They are paired stress tests and cannot estimate a population error rate.
The insertion gap excludes any quiet already present in the prefix.
Token times describe model output positions, never proven speech ends.
"""

import argparse
import csv
import hashlib
import json
import math
import os
import time
from collections import defaultdict
from importlib.metadata import version
from pathlib import Path

from scripts.alternate_asr import VERSIONS
from workers.turn_policy import Floor, identity, tokens

RATE = 16_000
FRAME = 160  # Floor operates on 10 ms at 16 kHz
HORIZON = 1600 * 16
MAX_SAMPLES = 10 * RATE
PAD = 2048  # Only for the decoder, as in workers.recognize.transcribe
GROUPS = ("challenge-1", "challenge-2")
MODELS = ("v2", "v3")
GAPS = (0, 100)
GAINS = (1, 1 / 32)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def recording(path):
    import soundfile as sf

    if path.is_symlink():
        raise ValueError("Expected an original challenge recording")
    with sf.SoundFile(path) as stream:
        if (stream.samplerate, stream.channels, stream.subtype) != (RATE, 1, "PCM_16"):
            raise ValueError("Expected mono PCM16 at 16 kHz")
        if not 0 < len(stream) <= MAX_SAMPLES:
            raise ValueError("Unexpected recording duration")
        return stream.read(dtype="int16")


def prefix_audio(clean):
    """Remove only the fixed 125 ms zero pad from bench.challenges.clip.

    Keep every speech sample. Round up to a frame boundary with zeros from
    that same pad. The clean control reproduces the original file exactly
    through EOF and has the same observation horizon as all its variants.
    """
    if len(clean) <= RATE // 8 or clean[-RATE // 8 :].any():
        raise ValueError("Missing right padding")
    stop = len(clean) - RATE // 8
    stop += -stop % FRAME
    if stop + HORIZON > MAX_SAMPLES:
        raise ValueError("Window would lose the beginning of the request")
    return clean[:stop]


def first_region(correction):
    """Take the first voiced region up to its first 110 ms pause.

    The same clip provides a short, real interruption for every request of
    that voice. No recognizer output or written word determines the cut.
    """
    floor = Floor()
    start = None
    for i in range(0, len(correction) - FRAME + 1, FRAME):
        if floor.push(correction[i : i + FRAME].tolist(), active=True):
            if start is None:
                start = i
        elif start is not None and floor.quiet >= 110:
            stop = i + FRAME - floor.quiet * 16
            if stop - start < 3 * FRAME:
                break
            return correction[start:stop]
    raise ValueError("No isolated initial correction region")


def suffixes(region):
    import numpy as np

    quiet = np.zeros(HORIZON, dtype="<i2")
    yield "clean", None, None, quiet
    # False-onset stress control. A deterministic 30 ms alternating burst
    # trips the ordinary acoustic restart detector but carries no words.
    burst = quiet.copy()
    burst[3200 : 3200 + 3 * FRAME] = np.tile([130, -130], 3 * FRAME // 2)
    yield "burst", 200, None, burst
    for gap in GAPS:
        start = gap * 16
        if start + len(region) + RATE > HORIZON:
            raise ValueError("Need at least one second of quiet after the correction")
        for gain in GAINS:
            tail = quiet.copy()
            tail[start : start + len(region)] = np.rint(region * float(gain))
            if not tail.any():
                raise ValueError("Correction lost to quantization")
            yield "correction", gap, gain, tail


def acoustics(prefix, tail):
    floor = Floor()
    for i in range(0, len(prefix), FRAME):
        floor.push(prefix[i : i + FRAME].tolist(), active=True)
    covered, prefix_quiet = floor.total, floor.quiet
    floor.mark(covered)
    active = 0
    for i in range(0, len(tail), FRAME):
        active += floor.push(tail[i : i + FRAME].tolist(), active=True)
    # A delayed primary final marks the same coverage retrospectively.
    # Floor.mark reconstructs this veto from the last restart and cluster.
    immediate = floor.resumed
    floor.mark(covered)
    return dict(
        coverage_ms=covered,
        prefix_quiet_ms=prefix_quiet,
        received_ms=floor.total,
        quiet_ms=floor.quiet,
        active_after_ms=active * 10,
        restart=floor.last_restart > covered,
        resumed=immediate,
        resumed_delayed=floor.resumed,
    )


def timing(result, samples):
    """Keep token emission times distinct from speech boundaries.

    Exclude invalid clocks, timestamps in artificial padding and unaligned
    token lists. Missing timing never counts as evidence of no later word.
    """
    pieces = getattr(result, "tokens", None)
    pieces = [] if pieces is None else list(pieces)
    pieces = [p.decode(errors="replace") if isinstance(p, bytes) else str(p) for p in pieces]
    times = getattr(result, "timestamps", None)
    raw = dict(pieces=pieces, token_ms=[], last_token_ms=None, last_lexical_ms=None)
    if times is None or not len(times):
        return dict(raw, timing="missing")
    if len(times) != len(pieces):
        return dict(raw, timing="unaligned")
    try:
        stamps = [float(s) * 1000 for s in times]
    except (TypeError, ValueError, OverflowError):
        return dict(raw, timing="malformed")
    if any(not math.isfinite(s) or s < 0 or s >= samples / 16 for s in stamps):
        return dict(raw, timing="outside_window")
    if any(a > b for a, b in zip(stamps, stamps[1:], strict=False)):
        return dict(raw, timing="reversed")
    if len(stamps) > 1 and not any(stamps):
        return dict(raw, timing="all_zero")
    raw["token_ms"] = [round(t, 3) for t in stamps]
    raw["last_token_ms"] = raw["token_ms"][-1]
    for word, t in zip(pieces, raw["token_ms"], strict=True):
        if any(c.isalnum() for c in word):
            raw["last_lexical_ms"] = t
    return dict(raw, timing="ok" if raw["last_lexical_ms"] is not None else "nonlexical")


def decode(model, pcm):
    """The model sees only independent PCM snapshots. Never supply a transcript."""
    import numpy as np

    if not 0 < len(pcm) <= MAX_SAMPLES or pcm.ndim != 1 or pcm.dtype != np.dtype("<i2"):
        raise ValueError("Expected a bounded PCM16 window")
    start = time.perf_counter_ns()
    stream = model.create_stream()
    stream.accept_waveform(RATE, np.pad(pcm.astype(np.float32) / 32768, (0, PAD)))
    model.decode_stream(stream)
    result = stream.result
    elapsed = time.perf_counter_ns() - start
    return dict(
        samples=len(pcm),
        pcm_sha256=hashlib.sha256(pcm).hexdigest(),
        text=result.text.strip(),
        decode_ms=round(elapsed / 1e6, 3),
        **timing(result, len(pcm)),
    )


def observe(model, prefix, region, tail_cache):
    """Freeze a causal earlier reading before constructing any continuation."""
    import numpy as np

    prior = decode(model, prefix)
    for kind, gap, gain, tail in suffixes(region):
        window = decode(model, np.concatenate([prefix, tail]))
        key = tail.tobytes()
        if key not in tail_cache:
            tail_cache[key] = decode(model, tail)
        yield dict(
            kind=kind,
            gap_ms=gap,
            gain=gain,
            prior=prior,
            window=window,
            tail=tail_cache[key],
            **acoustics(prefix, tail),
        )


def words(text):
    return tuple(w for w in tokens(text) if w)


def score(trial, reference):
    """Score after collection. The clean reference never enters the decoder."""
    prior, full, tail = (trial[k] for k in ("prior", "window", "tail"))
    if (
        prior["samples"] != trial["coverage_ms"] * 16
        or full["samples"] != trial["received_ms"] * 16
        or full["samples"] - prior["samples"] != tail["samples"]
        or tail["samples"] != HORIZON
    ):
        raise ValueError("Inconsistent observation clocks")
    base, later = prior["text"], full["text"]
    valid = any(c.isalnum() for c in base)
    same = valid and words(base) == words(later)
    known = full["timing"] == "ok"
    late = known and full["last_lexical_ms"] >= trial["coverage_ms"]
    tail_word = any(c.isalnum() for c in tail["text"])
    row = {k: v for k, v in trial.items() if k not in ("prior", "window", "tail")}
    return dict(
        row,
        prefix_text=base,
        window_text=later,
        tail_text=tail["text"],
        prefix_sha256=prior["pcm_sha256"],
        window_sha256=full["pcm_sha256"],
        prefix_last_ms=prior["last_lexical_ms"],
        last_token_ms=full["last_token_ms"],
        last_lexical_ms=full["last_lexical_ms"],
        window_decode_ms=full["decode_ms"],
        timing=full["timing"],
        prefix_exact=words(base) == words(reference),
        window_reads_clean=words(later) == words(reference),
        blank_prefix=not valid,
        blank_window=not any(c.isalnum() for c in later),
        same_identity=valid and identity(base) == identity(later),
        same_words=same,
        timing_available=known,
        late_token=late,
        tail_word=tail_word,
        same_with_late_token=same and late,
        same_with_tail_word=same and tail_word,
        same_without_timing=same and not known,
        same_without_lexical_warning=same and not (late or tail_word),
        same_without_any_warning=same and known and not (late or tail_word or trial["resumed"]),
        same_without_delayed_warning=same
        and known
        and not (late or tail_word or trial["resumed_delayed"]),
    )


def pair(rows, sources):
    """Compare the other model's prefix to this model's full window.

    Keep baseline failures in the denominator. Among windows where both
    decoders agree on the clean control, count how often *both* still
    produce those same words after the additional samples.
    """
    conditions = {("clean", None, None), ("burst", 200, None)}
    conditions.update(("correction", gap, gain) for gap in GAPS for gain in GAINS)
    expected = {(model, *source, *case) for source in sources for model in MODELS for case in conditions}
    index = {}
    for row in rows:
        key = tuple(row[k] for k in ("model", "group", "file", "kind", "gap_ms", "gain"))
        if key not in expected or key in index:
            raise ValueError("Duplicate or unexpected observation")
        index[key] = row
    if index.keys() != expected:
        raise ValueError("Incomplete matched observations")
    for (model, group, file, *case), row in index.items():
        other = MODELS[1] if model == MODELS[0] else MODELS[0]
        peer = index[other, group, file, *case]
        clean = index[model, group, file, "clean", None, None]
        peer_clean = index[other, group, file, "clean", None, None]
        if (
            row["window_sha256"] != peer["window_sha256"]
            or row["prefix_sha256"] != peer["prefix_sha256"]
            or row["prefix_sha256"] != clean["prefix_sha256"]
            or row["prefix_text"] != clean["prefix_text"]
        ):
            raise ValueError("Different prefix or waveform across checks")
        target = words(peer["prefix_text"])
        cross = not peer["blank_prefix"] and words(row["window_text"]) == target
        supported = peer_clean["same_words"] and words(clean["window_text"]) == target
        unchanged = supported and peer["same_words"] and cross
        late = row["late_token"] or peer["late_token"]
        tail = row["tail_word"] or peer["tail_word"]
        timed = row["timing_available"] and peer["timing_available"]
        unflagged = unchanged and timed and not (late or tail)
        yield dict(
            row,
            earlier_model=other,
            cross_model_match=cross,
            cross_model_match_on_correct_prefix=cross and peer["prefix_exact"],
            clean_consensus=supported,
            consensus_unchanged=unchanged,
            consensus_unchanged_correct_prefix=unchanged and peer["prefix_exact"],
            consensus_with_late_token=unchanged and late,
            consensus_with_tail_word=unchanged and tail,
            consensus_missing_timing=unchanged and not timed,
            consensus_without_asr_warning=unflagged,
            consensus_without_any_warning=unflagged and not (row["resumed"] or peer["resumed"]),
            consensus_without_delayed_warning=unflagged
            and not (row["resumed_delayed"] or peer["resumed_delayed"]),
        )


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        key = tuple(row[k] for k in ("model", "kind", "gap_ms", "gain"))
        groups[key].append(row)
    for (model, kind, gap, gain), group in groups.items():
        fields = [k for k, v in group[0].items() if isinstance(v, bool)]
        yield dict(
            model=model,
            kind=kind,
            gap_ms=gap,
            gain=gain,
            n=len(group),
            **{k: sum(r[k] for r in group) for k in fields},
        )


def write_csv(path, rows):
    with path.open("x", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(out):
    from workers.check_speech import decoder

    if out.exists():
        raise FileExistsError(out)
    sources = [
        Path(__file__),
        Path("bench/challenges.py"),
        Path("workers/check_speech.py"),
        Path("workers/turn_policy.py"),
        Path("scripts/alternate_asr.py"),
    ]
    audio = {}
    for group in GROUPS:
        root = Path("runs/inputs") / group
        manifest = root / "clean/input.json"
        correction = root / "barge/02.flac"
        paths = [root / f"clean/{i:02d}.flac" for i in range(1, 11)]
        sources.extend([manifest, correction, *paths])
        audio[group] = (manifest, correction, paths)
    hashes = {str(p): sha(p) for p in sources}
    for name in MODELS:
        for file, digest in VERSIONS[name][1].items():
            if sha(Path(".local/models") / ("parakeet-" + name) / file) != digest:
                raise ValueError("Unexpected model checksum")
    out.mkdir(parents=True, exist_ok=False)
    plan = dict(
        description=__doc__,
        inputs=hashes,
        models={name: VERSIONS[name] for name in MODELS},
        packages={p: version(p) for p in ("numpy", "soundfile", "sherpa-onnx")},
        threads=1,
        rate=RATE,
        horizon_samples=HORIZON,
        pad_samples=PAD,
        gap_ms=GAPS,
        gains=GAINS,
        clean_source="20 development macOS synthetic speech recordings from bench.challenges",
        correction_source="First active region of barge/02.flac from the same challenge, before a 110 ms pause",
        floor="Zero initial noise. Mark at prefix receipt and retrospectively at full-window receipt.",
        timing="Late means a lexical token timestamp at or after prefix coverage. Invalid timing is unavailable.",
        tail_cache="Reused only for byte-identical tail PCM within one model",
    )
    (out / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    log = out / "observed.jsonl"
    with log.open("x") as f:
        for name in MODELS:
            model = decoder(name, threads=1)
            cache = {}
            for group, (_, correction, paths) in audio.items():
                region = first_region(recording(correction))
                for path in paths:
                    prefix = prefix_audio(recording(path))
                    for trial in observe(model, prefix, region, cache):
                        data = dict(model=name, group=group, file=path.name, region_samples=len(region))
                        print(json.dumps(dict(data, **trial), allow_nan=False), file=f, flush=True)
                print(f"Finished {name} {group}", flush=True)
            del model
    if hashes != {str(p): sha(p) for p in sources}:
        raise ValueError("Source or audio changed during collection")
    refs = {}
    for group, (manifest, _, paths) in audio.items():
        turns = json.loads(manifest.read_text())["turns"]
        for turn, path in zip(turns, paths, strict=True):
            if turn["file"] != path.name or not words(turn["text"]):
                raise ValueError("Unmatched reference")
            refs[group, path.name] = turn["text"]
    rows = []
    for item in map(json.loads, log.read_text().splitlines()):
        rows.append(score(item, refs[item["group"], item["file"]]))
    rows = list(pair(rows, refs))
    write_csv(out / "detail.csv", rows)
    write_csv(out / "summary.csv", list(summarize(rows)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    os.umask(0o077)
    for library in (
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "VECLIB_MAXIMUM_THREADS",
    ):
        os.environ[library] = "1"
    run(parser.parse_args().out)
