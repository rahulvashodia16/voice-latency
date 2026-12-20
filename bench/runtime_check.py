"""Call diagnostics. Preserve every attempt, without changing any judgment.

A callback or capture peak can be outside a reply's critical path. Report them
per call, never assign a call peak as a per-turn delay. Only the aligned stereo
track can provide an acoustic response time.
"""

import argparse
import json
import statistics
from pathlib import Path

from bench.development import sheet
from bench.trial import load_plan, sha


def samples(series):
    if not series:
        return None, None
    return round(statistics.median(series), 3), round(max(series), 3)


def diagnostic(record):
    events = record.get("events", [])
    network = record.get("network", {})
    host = network.get("controller") or record.get("controller", {})
    media = next((e.get("media", {}) for e in reversed(events) if e["event"] == "input_stats"), {})
    observed = [r[1] for r in host.get("load", [])]
    middle, high = samples(observed)
    previews = [e for e in events if e["event"] == "preview_connected"]
    fields = dict(
        controller_callbacks=host.get("callbacks"),
        controller_peak_ms=host.get("peak_delay_ms"),
        controller_over_20ms=host.get("over_20ms"),
        load1_median=middle,
        load1_peak=high,
        loop_samples=media.get("loop_lag", {}).get("count"),
        loop_peak_ms=media.get("loop_lag", {}).get("peak_ms"),
        capture_samples=media.get("capture_wait", {}).get("count"),
        capture_peak_ms=media.get("capture_wait", {}).get("peak_ms"),
        capture_pending=media.get("in_flight"),
        gaps=len(network["gaps"]) if "gaps" in network else None,
        callback_delays=len(network["callback_delays"]) if "callback_delays" in network else None,
        preview_start_ms=previews[0].get("elapsed_ms") if previews else None,
    )
    for name in (
        "preview_connected",
        "preview_unavailable",
        "preview_dropped",
        "preview_disconnected",
        "idle_connection_retired",
        "draft_retry",
        "speech_retry",
        "draft_error",
        "provider_error",
        "generation_sent",
        "manual_end_requested",
        "conditional_hold",
        "continuation",
    ):
        fields[name] = sum(e["event"] == name for e in events) if events else None
    return fields


def call_rows(folder):
    plan, log = load_plan(folder)
    for label, group in plan["calls"].items():
        events = [e for e in log if e.get("label") == label]
        saved = [e for e in events if e["state"] == "recorded"]
        if len(saved) > 1:
            raise ValueError("Multiple recordings for one label")
        result = dict(
            run=folder.name,
            label=label,
            offers=len(group),
            attempts=sum(e["state"] == "started" for e in events),
            recorded=bool(saved),
        )
        if saved:
            path = folder / (label + ".json")
            if (
                sha(path) != saved[0]["record_sha256"]
                or sha(path.with_suffix(".flac")) != saved[0]["audio_sha256"]
            ):
                raise ValueError("Changed recording")
            result.update(diagnostic(json.loads(path.read_text())))
        yield result


def report(folders):
    for folder in folders:
        yield from call_rows(folder)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("dest", type=Path)
    cli.add_argument("folders", type=Path, nargs="+")
    args = cli.parse_args()
    sheet(args.dest, list(report(args.folders)))
