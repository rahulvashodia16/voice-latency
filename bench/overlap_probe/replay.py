"""Offline microphone replay with synthetic primary-event timing."""

from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns

from workers.turn_policy import Floor

from .candidate import Probe

HERE = Path(__file__).resolve().parent


def ceil20(t):
    return 20 * ((t + 19) // 20)


def check_lock():
    for line in (HERE / "FROZEN.sha256").read_text().splitlines():
        digest, filename = line.split(maxsplit=1)
        if sha256((HERE / filename).read_bytes()).hexdigest() != digest:
            raise ValueError("Source changed after freeze: " + filename)


def clock(covered_ms, offset):
    return round(1000 * ((covered_ms + offset) / 1000)) - offset


def replay(engine, pcm, start, end, lag, *, offset=0, timings=None, updates=False, playing=True):
    """The detector never receives a future call event, corpus ID or end-of-file signal.

    A provisional hold occurs at the first 20 ms block with a recent confirmed
    Floor restart, or on primary StartOfTurn if output is still audible.
    Silence while held reflects playout, not the time a draft was authorized.
    """
    floor = Floor()
    network = Probe(engine, timings=None if timings is None else timings["infer"])
    held = until = None
    broken = opened = admitted = False
    start_at, end_at = ceil20(start + lag), ceil20(end + lag)
    if len(pcm) < end_at * 16 or start_at >= end_at:
        raise ValueError("Insufficient microphone observations")
    for samples in pcm[: end_at * 16].reshape(-1, 160):
        frame = memoryview(samples)
        voiced = floor.push(frame, active=False)
        t = floor.total
        audible = playing and (held is None or t > until)
        network.push(frame, at_ms=t, voiced=voiced, playing=audible)
        if t % 20:
            continue
        if held is not None and t >= until:
            broken = True
        if held is None and playing and floor.last_restart >= 0 and t - floor.last_restart < 60:
            held, until = t, t + 260
        if not broken and held is not None and floor.voiced >= 160:
            until = held + 1250
        if t == start_at:
            if held is None and playing:
                held, until = t, t + 260
            opened = network.begin(1, clock(start, offset), held if not broken else None)
            admitted = opened and network.veto_at is None
            if opened:
                # Keep a shadow of the counterfactual hold for final-only controls.
                until = held + 1250
        elif t == end_at:
            before = perf_counter_ns() if timings is not None else None
            result = network.finish(1, clock(end, offset), held if not broken else None)
            if timings is not None:
                timings["finish"].append(perf_counter_ns() - before)
        elif updates and t > start_at and (t - start_at) % 80 == 0:
            network.update(1, clock(t - lag, offset), held if not broken else None)
    return dict(
        start=start,
        end=end,
        lag=lag,
        start_at=start_at,
        end_at=end_at,
        held=held if held is not None else -1,
        opened=opened,
        hold_ms=min(end_at, until) - held if held is not None else 0,
        admitted=admitted,
        prefix_veto=network.veto_reason,
        extra_ms=max(0, (network.veto_at or end_at) - start_at) if admitted else 0,
        broken=broken,
        **asdict(result),
    )
