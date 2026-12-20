"""Verify the decoded markers against stored RTC frames and join the loopback echo logs."""

import argparse
import json
from pathlib import Path

import soundfile as sf

from bench.development import sheet
from bench.native_race import FREQ, RATE, power
from bench.network import PROFILES
from bench.trial import sha


def marker(path):
    data = json.loads(path.read_text())
    pcm = path.with_suffix(".flac")
    audio, sr = sf.read(pcm, dtype="int16")
    frames = data["frames"]
    (action,) = data["actions"]
    if sr != RATE or len(audio) % len(frames) or audio.ndim != 1:
        raise ValueError("Frame layout differs")
    for track, frame in zip(audio.reshape(len(frames), -1), frames, strict=True):
        for key, hz in FREQ.items():
            if abs(power(track.tobytes(), hz) - frame[key]) > 0.11:
                raise ValueError("Tone detector disagrees with stored frames")
    summary = data["summary"]
    hits = {k: [f["ms"] for f in frames if f[k] >= 1000] for k in FREQ}
    if any(len(v) != summary[k] for k, v in hits.items()):
        raise ValueError("Incorrect hit count")
    gap = round(max(hits["sent"] + hits["superseded"], default=action["cut"]) - action["cut"], 1)
    if gap != summary["last_old_relative_ms"]:
        raise ValueError("Changed cancellation timestamp")
    return dict(
        run=path.parent.name,
        **summary,
        requested_ms=action["requested_ms"],
        elapsed_ms=round(action["cut"] - action["started"], 2),
        audio_sha256=sha(pcm),
        log_sha256=sha(path),
    )


def echo(path):
    r = json.loads(path.read_text())
    n = r.get("network", {})
    s = n.get("simulation", {})
    if n:
        if r["audio_sha256"] != sha(path.with_suffix(".flac")):
            raise ValueError("Changed echo waveform")
        for key in ("up", "down"):
            if s[key]["offered"] != sum(s[key][k] for k in ("dropped", "cancelled", "delivered")):
                raise ValueError("Unreconciled transmission")
    return dict(
        run=path.parent.name,
        profile=r["profile"],
        seed=r["seed"],
        status=r["status"],
        load1=round(r["load"][0], 2),
        echo_ms=r.get("echo_ms"),
        correlation=r.get("echo_correlation"),
        late=s.get("late"),
        played=s.get("played"),
        down=n.get("down"),
        up=n.get("up"),
        upstream_drops=s.get("up", {}).get("dropped"),
        downstream_drops=s.get("down", {}).get("dropped"),
        max_delay_ms=n.get("pacing", {}).get("max_delay_ms"),
        error=r.get("error"),
        audio_sha256=r.get("audio_sha256"),
        log_sha256=sha(path),
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    cli.add_argument("--markers", nargs="+", type=Path, required=True)
    cli.add_argument("--wire", nargs="+", type=Path, required=True)
    args = cli.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    sheet(
        args.out / "cancellation.csv",
        [marker(p) for run in args.markers for p in sorted(run.glob("*.json"))],
    )
    sheet(
        args.out / "echo.csv",
        [echo(run / (profile + ".json")) for run in args.wire for profile in PROFILES],
    )
