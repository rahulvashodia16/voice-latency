"""Second pass over captured audio, independent of any server or provider timestamp."""

from __future__ import annotations

import argparse
import html
import json
import math
import random

import numpy as np
import soundfile as sf

from bench.export import DEST, PHASES, write_csv
from bench.phone import read_clip
from bench.run import OUT, boundary_check, save_json
from bench.scoring import wav_clock
from bench.stats import quantile


def spark(signal, rate, center, color):
    step = rate // 1000
    start = center - 100 * step
    selected = np.pad(
        signal[max(0, start) : max(0, start + 200 * step)],
        (max(0, -start), max(0, start + 200 * step - len(signal))),
    )
    samples = selected[: 200 * step].astype(float).reshape(200, step)
    power = np.sqrt(np.mean(samples**2, axis=1)) / 32768
    levels = np.clip(24 * np.log10(1 + power * 360), 0, 48)
    coords = " ".join(f"{i * 1.8:.1f},{48 - x:.1f}" for i, x in enumerate(levels))
    return (
        f'<svg viewBox="0 0 360 49" width="360" height="49"><polygon fill="{color}" '
        f'points="0,48 {coords} 360,48"/><path stroke="#de521f" d="M180 0 V48"/></svg>'
    )


def review(folder, expected, chosen):
    meta = json.loads((folder / "record.json").read_text())
    clock = meta["clock"]
    if not clock or not (folder / "call.wav").exists():
        return None, None
    clock = wav_clock(clock)
    pcm, rate = sf.read(folder / "call.wav", dtype="int16")
    end = clock["inputEnd"]
    offset = clock["offset"]
    key = (meta["row"]["clip_id"], rate)
    if key not in expected:
        expected[key] = read_clip(*key)
    original = expected[key]
    n = min(end - offset, len(original), len(pcm) - offset)
    error = int(np.max(np.abs(pcm[offset : offset + n, 0].astype(int) - original[:n])))
    if offset != meta["clock"]["offset"] and error > 1:
        raise ValueError(f"Unverified pre-roll alignment for {folder.name}")
    check = boundary_check(meta, pcm)
    gap = check["standard_ms"]
    borderline = gap is not None and abs(gap - 500) <= 30
    unstable = check["crosses_500"]
    out = dict(
        id=folder.name,
        phase=folder.parent.name,
        max_input_error=error,
        **check,
        near_500=borderline,
        selected=chosen or borderline or unstable,
    )
    entry = None
    if gap is not None and out["selected"]:
        onset = end + round(gap * rate / 1000)
        flag = "<br><b>Inconclusive</b>" if unstable else ""
        entry = (
            f"<tr><td><b>{html.escape(folder.name)}</b><br>{gap:g} ms{flag}</td><td>"
            + spark(pcm[:, 0], rate, end, "#217862")
            + "</td><td>"
            + spark(pcm[:, 1], rate, onset, "#6355b8")
            + "</td>"
            + f"<td>{check['range_low_ms']}<br>{check['range_high_ms']}</td></tr>"
        )
    return out, entry


def audit():
    result = []
    entries = []
    wave = {}
    rng = random.Random(20261217)
    for phase in (*PHASES, "barge"):
        folders = sorted(
            f.parent for f in (OUT / phase).glob("*/call.wav") if (f.parent / "record.json").exists()
        )
        chosen = set(rng.sample(folders, math.ceil(len(folders) * 0.10)))
        for f in folders:
            row, section = review(f, wave, f in chosen)
            if row:
                result.append(row)
            if section:
                entries.append(section)
    write_csv(DEST / "detector.csv", result)
    summary = dict(
        recordings=len(result),
        reviewed=len(entries),
        input_mismatch=[r["id"] for r in result if r["max_input_error"] > 1],
        near=[r["id"] for r in result if r["near_500"]],
        sensitive=[r["id"] for r in result if r["crosses_500"]],
        sensitivity_p95_ms=quantile(
            [
                r["strict_ms"] - r["loose_ms"]
                for r in result
                if r["strict_ms"] is not None and r["loose_ms"] is not None
            ],
            95,
        ),
    )
    save_json(DEST / "audit.json", summary)
    page = """<!doctype html><html lang="en"><meta charset="utf-8">
<title>First-word timing review</title><style>body{font:15px -apple-system,sans-serif;max-width:970px;margin:32px auto;color:#192824}
table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #ccd5d0;padding:4px 7px;text-align:left}
td{font:12px monospace}th{position:sticky;top:0;background:#eee;height:32px}p{line-height:1.5;max-width:860px}
</style><h1>First-word timing review</h1><p>Each panel shows the 100 ms on either side of a marker. Green shows the end of the caller’s speech. Purple shows the start of the agent’s speech. The two panels use separate time windows. Height shows log-scaled energy.</p><p>The sample includes 10% of recordings per experiment, rounded up, plus all gaps within 30 ms of 500. The last column varies the energy thresholds on both tracks. Questions with added noise keep the original clean caller marker. A range spanning 500 ms is inconclusive. Signed gaps include overlaps. The scored table also checks content and errors.</p>
<table><thead><tr><th>Trial</th><th>Caller ends</th><th>Agent begins</th><th>Low / high</th></tr></thead><tbody>"""
    (DEST / "Review.html").write_text(page + "".join(entries) + "</tbody></table></html>")
    print(summary)
    return summary


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    audit()
