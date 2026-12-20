"""Read-only PCM delivery diagnostics. No speech scoring or time corrections.

All sample ranges are half open. Offsets are diagnostics only. Unmatched
regions are evidence gaps, not necessarily physically deleted samples.
"""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import soundfile as sf

RATE = 48000
ANCHOR = 32


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def reference(path):
    """Recreate device.read_inputs -> float32 ask() -> worklet quantization."""
    data, rate = sf.read(path, dtype="float32")
    if data.ndim != 1 or not len(data) or not np.isfinite(data).all():
        raise ValueError("Expected a finite, nonempty mono source")
    if rate != RATE:
        from scipy.signal import resample_poly

        data = resample_poly(data, RATE, rate).astype(np.float32)
    return np.floor(data.astype(np.float64) * 32768 + 0.5).clip(-32768, 32767).astype(np.int32)


class Index:
    """Find unique ±1-count windows without amplitude normalization or time warping."""

    def __init__(self, pcm):
        self.pcm = pcm
        self.order = np.argsort(pcm.astype(np.int16), kind="stable")
        self.bins = np.r_[0, np.bincount(pcm + 32768, minlength=65536).cumsum()]

    def unique(self, block):
        k = int(np.argmax(np.abs(block)))
        if abs(block[k]) <= 2:
            return None
        v = int(block[k]) + 32768
        lo, hi = self.bins[max(0, v - 1)], self.bins[min(65536, v + 2)]
        if hi - lo > 4096:  # flat or unusually repetitive audio, insufficient evidence
            return None
        starts = self.order[lo:hi] - k
        starts = starts[(starts >= 0) & (starts + len(block) <= len(self.pcm))]
        for j in (0, len(block) - 1, len(block) // 2):
            starts = starts[np.abs(self.pcm[starts + j] - block[j]) <= 1]
        if not len(starts):
            return None
        windows = self.pcm[starts[:, None] + np.arange(len(block))]
        found = starts[(np.abs(windows - block) <= 1).all(axis=1)]
        return int(found[0]) if len(found) == 1 else None


def matching_runs(x, y):
    """Find monotonically ordered runs supported by unique source and recorder anchors."""
    source, recorded = Index(x), Index(y)
    a = cursor = b = 0
    while cursor + ANCHOR <= len(x):
        block = x[cursor : cursor + ANCHOR]
        at = recorded.unique(block)
        if at is None or at < b or source.unique(block) != cursor:
            cursor += ANCHOR // 2
            continue
        lag = at - cursor
        left = max(a, b - lag)
        right = min(len(x), len(y) - lag)
        errs = np.flatnonzero(np.abs(x[left:cursor] - y[left + lag : at]) > 1)
        if len(errs):
            left += int(errs[-1]) + 1
        edge = cursor + ANCHOR
        while edge < right:
            end = min(edge + 16384, right)
            errs = np.flatnonzero(np.abs(x[edge:end] - y[edge + lag : end + lag]) > 1)
            if len(errs):
                edge += int(errs[0])
                break
            edge = end
        yield left, edge, left + lag, edge + lag
        a = cursor = edge
        b = edge + lag


def interval(data, a, b):
    return dict(
        span=[a, b],
        frames=b - a,
        peak=int(np.abs(data[a:b]).max(initial=0)),
        above_one_count=int(np.count_nonzero(np.abs(data[a:b]) > 1)),
    )


def fixed_offset(x, y, lag):
    """Compare one contiguous reference placement, keeping every mismatch."""
    lo, hi = max(0, -lag), min(len(x), len(y) - lag)
    if hi <= lo:
        return dict(offset=lag, outside=len(x), different=None, max_error=None)
    error = np.abs(x[lo:hi] - y[lo + lag : hi + lag])
    return dict(
        offset=lag,
        outside=len(x) - len(error),
        different=int(np.count_nonzero(error > 1)),
        max_error=int(error.max()),
    )


def compare(source, captured, original_start=None):
    x, y = (np.asarray(v, dtype=np.int32) for v in (source, captured))
    if any(v.ndim != 1 or not len(v) or v.min() < -32768 or v.max() > 32767 for v in (x, y)):
        raise ValueError("Expected nonempty one-dimensional PCM16")
    runs = list(matching_runs(x, y))
    out = dict(
        source_frames=len(x),
        recording_frames=len(y),
        tolerance=1,
        runs=[dict(source=[i, j], mic=[a, b], offset=a - i) for i, j, a, b in runs],
    )
    if original_start is not None:
        out["at_saved_start"] = fixed_offset(x, y, int(original_start))
    if not runs:
        return dict(out, diagnostic="indeterminate", matched_frames=0)
    i, j, a, b = max(runs, key=lambda r: r[1] - r[0])
    out["at_longest_run_offset"] = fixed_offset(x, y, a - i)
    missing, extra = [], []
    left = 0
    prev = None
    for i, j, a, b in runs:
        if left < i:
            missing.append(interval(x, left, i))
        if prev is not None and prev < a:
            extra.append(interval(y, prev, a))
        left, prev = j, b
    if left < len(x):
        missing.append(interval(x, left, len(x)))
    outside = sum(int(np.count_nonzero(np.abs(z) > 1)) for z in (y[: runs[0][2]], y[prev:]))
    return dict(
        out,
        diagnostic="continuous" if not missing and not extra and not outside else "inspect",
        unmatched_source=missing,
        between_mic_runs=extra,
        outside_mic_above_one_count=outside,
        matched_frames=sum(j - i for i, j, _, _ in runs),
        unmatched_frames=sum(g["frames"] for g in missing),
        unmatched_above_one_count=sum(g["above_one_count"] for g in missing),
        extra_frames_between_matches=sum(g["frames"] for g in extra),
    )


def audit(source, recording, metadata=None, expected_source=None):
    """Inspect raw channel zero and preserve the original outcome in a separate field."""
    original = json.loads(Path(metadata).read_text()) if metadata else {}
    rows = original.get("turns", [])
    turn = rows[0] if len(rows) == 1 else {}
    saved = {k: turn[k] for k in ("aligned", "start", "end", "first", "ms") if k in turn}
    net = original.get("network") or original.get("recorder", {})
    saved.update(
        gaps=net.get("gaps"), incomplete=original.get("incomplete", False), status=original.get("status")
    )
    result = dict(source_sha256=digest(source), original=saved)
    if expected_source and result["source_sha256"] != expected_source:
        return dict(result, diagnostic="changed_source")
    if not Path(recording).is_file():
        return dict(result, diagnostic="missing_recording")
    result["recording_sha256"] = digest(recording)
    wanted = original.get("recording_sha256") or original.get("stereo") or original.get("sha")
    if wanted and result["recording_sha256"] != wanted:
        return dict(result, diagnostic="changed_recording")
    if len(rows) > 1:
        return dict(result, diagnostic="requires_isolated_call")
    with sf.SoundFile(recording) as stream:
        if stream.samplerate != RATE or stream.subtype != "PCM_16":
            return dict(result, diagnostic="requires_48khz_pcm16")
        data = stream.read(dtype="int16", always_2d=True)[:, 0]
    return dict(result, **compare(reference(source), data, turn.get("start")))


def trial(manifest, directory):
    """Emit each frozen device.py plan label, including absent and incomplete calls."""
    manifest, directory = Path(manifest), Path(directory)
    plan = json.loads((directory / ".trial" / "plan.json").read_text())
    scenario = json.loads(manifest.read_text())
    unchanged = digest(manifest) == plan["manifest"]
    for label, indices in plan["calls"].items():
        try:
            if Path(label).name != label:
                raise ValueError("Bad label")
            if not unchanged:
                row = dict(diagnostic="changed_manifest")
            elif len(indices) != 1:
                row = dict(diagnostic="requires_isolated_call")
            else:
                name = scenario["turns"][indices[0] - 1]["file"]
                if Path(name).name != name:
                    raise ValueError("Bad file name")
                meta = directory / (label + ".json")
                row = audit(
                    manifest.parent / name,
                    meta.with_suffix(".flac"),
                    meta if meta.is_file() else None,
                    plan["samples"][name],
                )
                row["has_receipt"] = meta.is_file()
        except Exception as exc:
            row = dict(diagnostic="unreadable", error=type(exc).__name__)
        yield dict(label=label, **row)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    one = cli.add_mutually_exclusive_group(required=True)
    one.add_argument("--pair", nargs=2, metavar=("MONO", "CAPTURE"))
    one.add_argument("--trial", nargs=2, metavar=("MANIFEST", "DIRECTORY"))
    cli.add_argument("--metadata", type=Path)
    if (args := cli.parse_args()).trial:
        if args.metadata:
            cli.error("--metadata belongs with --pair")
        for row in trial(*args.trial):
            print(json.dumps(row), flush=True)
    else:
        print(json.dumps(audit(*args.pair, args.metadata)))
