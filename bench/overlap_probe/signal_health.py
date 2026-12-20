"""Preflight checks on complete PCM16 collections. No filtering, no gain changes."""

import json
import warnings

import numpy as np


def preflight(items, *, name="input", report=None):
    """Inspect all (identifier, mono signed PCM16) values before model creation.

    Only aggregate levels are retained. Individual quiet recordings are never
    discarded. A completely unusable collection must not masquerade as success.
    """
    peaks = []
    max_frame_rms = []
    for _, pcm in items:
        x = np.asarray(pcm)
        if x.ndim != 1 or x.dtype.kind != "i" or x.itemsize != 2 or len(x) < 160:
            raise ValueError("Expected nonempty mono PCM16 with at least one 10 ms frame")
        y = x.astype("d")
        peaks.append(int(np.abs(y).max()))
        frames = y[: len(y) // 160 * 160].reshape(-1, 160)
        max_frame_rms.append(float(frames.std(axis=1).max()))
    if not peaks:
        raise ValueError(f"{name} has no recordings")
    peaks = np.array(peaks)
    maxima = np.array(max_frame_rms)
    quantiles = (0, 5, 50, 95, 100)
    summary = {
        "dataset": name,
        "n": len(peaks),
        "silent": int(np.sum(peaks == 0)),
        "peak_le_one": int(np.sum(peaks <= 1)),
        "any_frame_above_floor_min": int(np.sum(maxima > 85)),
        "percentiles": quantiles,
        "peak_pcm16": np.percentile(peaks, quantiles).tolist(),
        "loudest_frame_rms": np.round(np.percentile(maxima, quantiles), 3).tolist(),
    }
    message = None
    if np.max(peaks) == 0:
        message = "entire collection is digitally silent"
    elif np.max(peaks) <= 1:
        message = "all peaks are at most 1 PCM unit, possible float WAV rounded directly to int16"
    elif np.max(maxima) <= 85:
        message = "no 10 ms frame can cross the minimum Floor RMS threshold of 85"
    elif np.mean(peaks <= 1) >= 0.95:
        message = "at least 95 percent of clips are silent or peak at one PCM unit"
    summary["failure"] = message
    payload = json.dumps(summary, indent=2) + "\n"
    if report is not None:
        report.write_text(payload)
    print(payload, flush=True)
    if message:
        raise ValueError(f"{name} failed PCM preflight before inference: {message}")
    if np.any(peaks <= 1):
        warnings.warn(
            f"{name} contains quiet or rounded material, retaining every recording", stacklevel=2
        )
    return summary
