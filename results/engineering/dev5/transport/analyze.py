"""Read dev5 JSON only. Run with nice -n 18 python3 -B from the project root."""

import json
import re
from collections import Counter
from math import ceil
from pathlib import Path
from statistics import median


def summary(values):
    values = sorted(values)
    return [
        round(v, 2)
        for v in (min(values), median(values), values[ceil(len(values) * 0.95) - 1], max(values))
    ]


def words(text):
    return re.findall(r"\b[\w']+\b", text.casefold())


calls, turns, windows = [], [], []
for path in sorted(Path("runs/dev5").glob("dev5-*/*.json")):
    if path.name not in {"livekit.json", "pipecat.json"}:
        continue
    data = json.loads(path.read_text())
    worker, arm = data["worker"], path.parent.name
    events = data["events"]
    assert data["rate"] == 48000
    assert data["variant"]["pcm"] and data["variant"]["strategy"] == "assisted"
    assert all(e["clock_id"] == "worker" for e in events)

    def get(label, turn=None, events=events):
        return [e for e in events if e["event"] == label and (turn is None or e.get("turn_id") == turn)]

    def one(label, turn=None):
        (item,) = get(label, turn)
        return item

    windows += [e["covered_ms"] for e in get("selection") + get("manual_end_requested")]
    stats = one("input_stats")
    assert stats["sizes"] == {"10.0": stats["frames"]}
    assert one("pcm_uplink")["packet_ms"] == 10 and not get("packet_gap")
    assert one("stt_connected")["offset_ms"] == 0
    (sent,) = one("recognition_usage")["audio_ms"]
    assert sent == stats["frames"] // 2 * 20
    accepted = one("output_accepted")
    calls.append(
        dict(
            name=arm + "-" + worker,
            worker=worker,
            preview=bool(get("preview_connected")),
            frames=stats["frames"],
            unsent=stats["frames"] * 10 - sent,
            queued=accepted["queued_ms"],
            capture=(accepted["ns"] - accepted["submitted_ns"]) / 1e6,
            submit=(accepted["submitted_ns"] - one("first_pcm", 1)["ns"]) / 1e6,
            max_capture=stats["media"]["capture_wait"]["peak_ms"],
            max_loop=stats["media"]["loop_lag"]["peak_ms"],
        )
    )

    samples = data["network"]["inbound"]
    assert all(len(sample) == 1 for sample in samples)
    assert len({(a["id"], a["ssrc"], a["peer"]) for (a,) in samples}) == 1
    assert len(get("confirmed")) == len(data["turns"]) == len(samples) - 1
    for i, (t, ((a,), (b,))) in enumerate(
        zip(data["turns"], zip(samples[:-1], samples[1:], strict=True), strict=True), 1
    ):

        def delta(key, a=a, b=b):
            return b[key] - a[key]

        # All elapsed worker durations are within this worker process.
        selected = get("selection", i)[-1]
        confirmed = one("confirmed", i)
        release = get("release", i)[0]
        (prepared,) = [e for e in get("prepared_pcm", i) if e["text"] == release["text"]]
        assert selected["text"] == release["request"]
        assert selected["ns"] <= confirmed["ns"] <= release["ns"]
        first = one("first_pcm", i)
        both = max(prepared["ns"], confirmed["ns"])
        assert first["ns"] >= max(release["ns"], both)
        first_token, last_token = (words(t["text"])[j] == words(selected["text"])[j] for j in (0, -1))
        assert t["ms"] == round((t["first"] - t["end"]) * 1000 / data["rate"], 3)

        # Both channels use the same Worklet frame counter and first captured
        # frame. The wire format contains 480 input samples per sequence.
        # Each output of the resampler is 160 samples. Exclude discontinuities.
        last_sound = selected["received_ms"] - selected["quiet_ms"]
        lower_ms = last_sound + confirmed["quiet_ms"]
        # last_sound can only advance between selection and confirmation.
        # Consequently lower_ms is a lower bound on the microphone cursor
        # at confirmation. No subtraction of process time from sample time.
        bound_frames = lower_ms * 48
        assert delta("jitterBufferEmittedCount") > 0
        turns.append(
            dict(
                name=arm + "-" + worker,
                worker=worker,
                arm=arm,
                turn=i,
                aligned=t["aligned"],
                recorded_gap=t["ms"],
                cursor_bound=(bound_frames - t["end"]) / 48,
                clean=t["aligned"] and not data["network"]["gaps"],
                late_at_select=(selected["received_ms"] * 48 - t["end"]) >= 24000,
                late_at_confirm=(bound_frames - t["end"]) >= 24000,
                remaining_bound=(t["first"] - bound_frames) / 48,
                floor_offset=(last_sound * 48 - t["end"]) / 48,
                trigger=get("flux_trigger", i)[-1]["trigger"],
                first_token=first_token,
                last_token=last_token,
                cover=selected["covered_ms"] - last_sound,
                ready_before_confirm=prepared["ns"] <= confirmed["ns"],
                ready_before_select=release["ready_before_trigger"],
                after_both=(first["ns"] - both) / 1e6,
                after_release=(first["ns"] - max(prepared["ns"], release["ns"])) / 1e6,
                voice_ready_after_permission=(prepared["ns"] - one("permission", i)["ns"]) / 1e6,
                jitter_ms=1000 * delta("jitterBufferDelay") / delta("jitterBufferEmittedCount"),
                concealed_ms=delta("concealedSamples") / 48,
                lost=delta("packetsLost"),
            )
        )

print("Range columns are minimum, median, nearest rank p95, maximum")
print("First voiced RTC submission per call")
for field in ("queued", "capture", "submit"):
    print(field, summary(c[field] for c in calls))
print("Total 10 ms input frames", sum(c["frames"] for c in calls))
print("Remaining ms at disconnect", Counter(c["unsent"] for c in calls))
for group in ("livekit", "pipecat", "all"):
    print(group)
    records = [r for r in turns if group == "all" or r["worker"] == group]
    aligned = [r for r in records if r["aligned"]]
    clean = [r for r in records if r["clean"]]
    warmed = [r for r in clean if r["ready_before_confirm"]]
    early = [r for r in clean if r["ready_before_select"]]
    print("all, aligned, continuous and aligned", len(records), len(aligned), len(clean))
    print("aligned only")
    for field in ("jitter_ms", "after_both", "after_release", "voice_ready_after_permission"):
        print(field, summary(r[field] for r in aligned))
    print("turns with concealment", sum(r["concealed_ms"] > 0 for r in aligned))
    print("packet loss count", sum(r["lost"] for r in aligned))
    print("continuous and aligned only")
    print("already >=500 ms at selection", sum(r["late_at_select"] for r in clean))
    for name, subset in (
        ("all", clean),
        ("ready by confirmation", warmed),
        ("ready by selection", early),
    ):
        print(
            name,
            len(subset),
            "already >=500 ms at confirmation",
            sum(r["late_at_confirm"] for r in subset),
            "remaining sample bound",
            summary(r["remaining_bound"] for r in subset),
        )
print(
    "Transcript edge matches by last trigger",
    Counter((r["trigger"], r["first_token"], r["last_token"]) for r in turns),
)
print("Coverage for manual", summary(r["cover"] for r in turns if r["trigger"] == "manual"))
print("Preview failures", [c["name"] for c in calls if not c["preview"]])
print("Decoded coverage modulo 80 ms", Counter(w % 80 for w in windows))
combined = [r for r in turns if r["clean"] and r["arm"] == "dev5-combined"]
print(
    "Combined arm",
    len(combined),
    "late by selection",
    sum(r["late_at_select"] for r in combined),
    "late by confirmation",
    sum(r["late_at_confirm"] for r in combined),
)
print("Combined cursor lower bound", summary(r["cursor_bound"] for r in combined))
print("Combined permission to prepared", summary(r["voice_ready_after_permission"] for r in combined))
for r in combined:
    if not r["late_at_confirm"]:
        print("Combined turn below bound", r["worker"], r["turn"], r["cursor_bound"], r["recorded_gap"])
