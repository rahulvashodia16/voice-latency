"""Development-only paired STT replay. No live call, answer or playout scoring.

Use INPUT.json OUTPUT [--limit N] for a dry plan. --paid opens fresh regional
sockets. --resume continues the same plan after all previously started pairs.
The limit selects a prefix, so a pilot can be extended without a second attempt.
"""

import argparse
import asyncio
import hashlib
import json
import logging
import math
import os
import statistics
import time
from contextlib import AsyncExitStack, closing, nullcontext
from pathlib import Path
from urllib.parse import urlencode

import numpy as np
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from bench.device import read_inputs
from bench.paired import controller_lock
from bench.transcription import edits, words
from bench.trial import durable, sha
from control.budget import CloudMeter
from workers.cloud import LEDGER
from workers.common import STT_MODEL, STT_URL
from workers.turn_policy import identity

ROOT = Path(__file__).resolve().parents[1]
SOURCES = (
    "bench/interim_stream.py",
    "bench/device.py",
    "bench/paired.py",
    "bench/transcription.py",
    "bench/trial.py",
    "control/budget.py",
    "workers/cloud.py",
    "workers/common.py",
    "workers/turn_policy.py",
)
URL = {"flux": STT_URL, "nova": "wss://api.in.deepgram.com/v1/listen"}
PCM = dict(encoding="linear16", sample_rate=16000)
SETTINGS = {
    "flux": dict(
        **PCM, model=STT_MODEL, eot_threshold=0.7, eager_eot_threshold=0.3, eot_timeout_ms=1500
    ),
    "nova": dict(
        **PCM,
        model="nova-3",
        language="en",
        channels=1,
        interim_results="true",
        punctuate="true",
        endpointing=300,
    ),
}
LEAD_MS, TAIL_MS, FRAME_MS = 400, 2000, 20
BYTES_MS = 32
FRAME = BYTES_MS * FRAME_MS
OPEN, CLOSE, GRACE = 6, 1, 2
QUIET = logging.Logger("interim_stream")
QUIET.disabled = True


class Direct(connect):
    def process_redirect(self, exc):
        return exc


def audio(clip):
    raw = np.rint(np.clip(clip, -1, 1) * 32767).astype("<i2").tobytes()
    return bytes(LEAD_MS * BYTES_MS) + raw + bytes(TAIL_MS * BYTES_MS + (-len(raw) % FRAME))


def reservation(payload):
    # Cover both handshakes, stream scheduling allowance and teardown even for the first socket.
    seconds = len(payload) / 32000 + len(SETTINGS) * (OPEN + CLOSE) + GRACE
    return math.ceil(seconds / 60) * 20_000


def prepare(path):
    scenario, clips = read_inputs(path, PCM["sample_rate"])
    turns = scenario["turns"]
    if not turns or any(not words(t["text"]) for t in turns):
        raise ValueError("Expected development turns with reference words")
    payloads = [audio(c) for c in clips]
    samples = [
        dict(
            sha256=sha(path.parent / t["file"]),
            pcm_sha256=hashlib.sha256(p).hexdigest(),
            frames=len(p) // FRAME,
            micros_per_socket=reservation(p),
        )
        for t, p in zip(turns, payloads, strict=True)
    ]
    plan = dict(
        schema=1,
        region="in",
        settings=SETTINGS,
        lead_ms=LEAD_MS,
        tail_ms=TAIL_MS,
        frame_ms=FRAME_MS,
        manifest=sha(path),
        samples=samples,
        sources={f: sha(ROOT / f) for f in SOURCES},
    )
    return plan, turns, payloads


class Rejected(Exception):
    pass


def event(arm, data, ms):
    """Whitelist transcript fields only. Never copy provider messages or metadata."""
    if data.get("type") in {"Error", "FatalError"} or data.get("error") or data.get("err_code"):
        raise Rejected
    if arm == "nova":
        if data.get("type") != "Results":
            return
        text = data["channel"]["alternatives"][0]["transcript"]
        final, pause = data["is_final"] is True, data.get("speech_final") is True
        kind = "Results"
    else:
        kind = data.get("event")
        if kind not in {"StartOfTurn", "Update", "EagerEndOfTurn", "TurnResumed", "EndOfTurn"}:
            return
        text = data.get("transcript") or ""
        final = pause = kind == "EndOfTurn"
    return dict(time_ms=ms, event=kind, text=text.strip(), is_final=final, speech_final=pause)


async def stream(ws, arm, queue, start, row):
    """Each sender sees only frames whose microphone deadlines have passed."""

    def elapsed():
        return round(1000 * (time.monotonic() - start) - LEAD_MS, 3)

    async def read():
        while True:
            raw = await ws.recv()
            arrival = elapsed()
            update = event(arm, json.loads(raw), arrival)
            if update:
                text = update["text"]
                if (
                    os.environ["DEEPGRAM_API_KEY"] in text
                    or "://" in text
                    or "authorization:" in text.lower()
                ):
                    raise Rejected
                row["events"].append(update)

    reader = asyncio.create_task(read())
    try:
        while item := await queue.get():
            if reader.done():
                reader.result()
            target, chunk = item
            await ws.send(chunk)
            row["send_slip_ms"].append(round(elapsed() - target, 3))
        # Equal observation window for both systems. No forced endpoint or transcript flush.
        await asyncio.sleep(0.25)
        if reader.done():
            reader.result()
    except Exception as exc:
        row["error"] = type(exc).__name__
        raise
    finally:
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)
        row["max_schedule_slip_ms"] = max(row["send_slip_ms"], default=None)


async def capture(payload, meter):
    rows = {arm: dict(events=[], send_slip_ms=[]) for arm in SETTINGS}
    sockets = {}
    queues = {arm: asyncio.Queue() for arm in SETTINGS}
    try:
        async with AsyncExitStack() as stack:
            for arm, params in SETTINGS.items():
                fee = reservation(payload)
                rows[arm]["receipt"] = meter.reserve("deepgram", fee, arm + " interim screen")
                begin = time.monotonic()
                async with asyncio.timeout(OPEN):
                    ws = await stack.enter_async_context(
                        Direct(
                            URL[arm] + "?" + urlencode(params),
                            additional_headers={
                                "Authorization": "Token " + os.environ["DEEPGRAM_API_KEY"]
                            },
                            proxy=None,
                            logger=QUIET,
                            close_timeout=CLOSE,
                        )
                    )
                    if arm == "flux" and json.loads(await ws.recv()).get("type") != "Connected":
                        raise Rejected
                    sockets[arm] = ws
                    rows[arm]["connect_ms"] = round((time.monotonic() - begin) * 1000, 3)

            start = time.monotonic()
            async with asyncio.timeout(len(payload) / 32000 + GRACE), asyncio.TaskGroup() as group:
                for name, ws in sockets.items():
                    group.create_task(stream(ws, name, queues[name], start, rows[name]))
                for end in range(FRAME, len(payload) + 1, FRAME):
                    target = start + end / 32000
                    while (delay := target - time.monotonic()) > 0:
                        await asyncio.sleep(delay)
                    frame = (end // BYTES_MS - LEAD_MS, payload[end - FRAME : end])
                    for queue in queues.values():
                        queue.put_nowait(frame)
                for queue in queues.values():
                    queue.put_nowait(None)
    except Exception as exc:
        # All setup and transport errors halt the batch. Never log exception text.
        if isinstance(exc, InvalidStatus):
            rows[arm]["status"] = exc.response.status_code
        for name, row in rows.items():
            aborted = isinstance(exc, ExceptionGroup) or (name != arm and len(sockets) < len(SETTINGS))
            row.setdefault("error", "PairAborted" if aborted else type(exc).__name__)
    return rows


def hypotheses(row):
    """Append finalized segments once. Every interim replaces the pending segment."""
    committed = []
    for e in row["events"]:
        text = e["text"]
        if text and e["is_final"]:
            committed.append(text)
        full = " ".join(committed if e["is_final"] or not text else [*committed, text])
        yield e, full


def score(row, reference, flux_text, end):
    ref = words(reference)
    target = identity(flux_text)
    first_ref = first_flux = final_ms = None
    final = ""
    segments = pauses = splits = early_pauses = 0
    pending_pause = False
    for e, full in hypotheses(row):
        ms = round(e["time_ms"] - end, 3)
        if e["text"]:
            if first_ref is None and words(full) == ref:
                first_ref = ms
            if first_flux is None and target and identity(full) == target:
                first_flux = ms
            if e["is_final"]:
                segments += 1
                splits += pending_pause
                pending_pause = False
                final, final_ms = full, ms
        if e["speech_final"]:
            pauses += 1
            early_pauses += ms < 0
            pending_pause = bool(segments)
    error = row.get("error")
    distance = edits(ref, words(final) if not error else [])
    return dict(
        final_text=final,
        final_ms=final_ms,
        reference_words=len(ref),
        edits=distance,
        final_exact=distance == 0,
        segments=segments,
        pauses=pauses,
        early_pauses=early_pauses,
        standalone_splits=splits,
        first_reference_ms=None if error else first_ref,
        first_flux_identity_ms=None if error else first_flux,
        error=error,
        max_schedule_slip_ms=row.get("max_schedule_slip_ms"),
    )


def timing(values):
    hits = [v for v in values if v is not None]
    return dict(
        ever=len(hits),
        before_end=sum(v < 0 for v in hits),
        median_ms_if_matched=statistics.median(hits) if hits else None,
        **{f"by_{k}_ms": sum(v <= k for v in hits) for k in (0, 100, 200, 300, 500)},
    )


def summarize(turns, history):
    cases = []
    for index, pair in enumerate(history, 1):
        if pair is None:
            pair = {arm: dict(events=[], error="Interrupted") for arm in SETTINGS}
        t = turns[index - 1]
        flux = pair["flux"]
        target = (
            ""
            if flux.get("error")
            else " ".join(e["text"] for e in flux["events"] if e["is_final"] and e["text"])
        )
        cases.append(
            dict(
                index=index,
                **{arm: score(row, t["text"], target, t["end_ms"]) for arm, row in pair.items()},
            )
        )

    arms = {}
    for arm in SETTINGS:
        rows = [case[arm] for case in cases]
        arms[arm] = dict(
            errors=sum(bool(r["error"]) for r in rows),
            missing_final=sum(not r["segments"] for r in rows),
            split_turns=sum(bool(r["standalone_splits"]) for r in rows),
            early_pause_turns=sum(bool(r["early_pauses"]) for r in rows),
            multiple_final_segments=sum(r["segments"] > 1 for r in rows),
            reference_words=sum(r["reference_words"] for r in rows),
            edits=sum(r["edits"] for r in rows),
            final_exact=sum(r["final_exact"] for r in rows),
            reference=timing([r["first_reference_ms"] for r in rows]),
            flux_identity=timing([r["first_flux_identity_ms"] for r in rows]),
            before_flux_final=sum(
                c[arm]["first_flux_identity_ms"] is not None
                and c[arm]["first_flux_identity_ms"] < c["flux"]["final_ms"]
                for c in cases
            ),
        )
    return dict(planned=len(turns), attempted=len(cases), arms=arms, turns=cases)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def history(log, signature, total):
    pairs = []
    with log.open() as stream:
        for line in stream:
            record = json.loads(line)
            if record.pop("sha256") != digest(record) or record["plan"] != signature:
                raise ValueError("Record or plan digest mismatch")
            if record["state"] == "started" and record["index"] == len(pairs) + 1 <= total:
                pairs.append(None)
            elif (
                record["state"] == "recorded"
                and record["index"] == len(pairs)
                and pairs
                and pairs[-1] is None
                and set(record["arms"]) == set(SETTINGS)
            ):
                pairs[-1] = record["arms"]
            else:
                raise ValueError("Unexpected attempt history")
    return pairs


async def run(path, output, *, paid=False, resume=False, limit=None):
    with controller_lock(LEDGER.parent) if paid else nullcontext():
        return await dispatch(path, output, paid, resume, limit)


async def dispatch(path, output, paid, resume, limit):
    plan, turns, payloads = prepare(path)
    stop = len(turns) if limit is None else limit
    if not 1 <= stop <= len(turns):
        raise ValueError("Limit must select a nonempty prefix")
    schedule, log = output / "plan.json", output / "records.jsonl"
    signature = digest(plan)
    if resume:
        if json.loads(schedule.read_text()) != plan:
            raise ValueError("Changed source, recordings or plan")
        pairs = history(log, signature, len(turns))
        # A crash can leave more starts than the last complete report. Never replay a
        # missing journal suffix, even when every surviving record still verifies.
        saved = output / "summary.json"
        if saved.exists():
            prior = json.loads(saved.read_text())
            n = prior["attempted"]
            checksum = prior.pop("records_sha256")
            if prior != dict(plan=signature, **summarize(turns, pairs[:n])) or (
                n == len(pairs) and checksum != sha(log)
            ):
                raise ValueError("Summary and attempt history disagree")
    else:
        pairs = []
    first = len(pairs)
    cost = sum(s["micros_per_socket"] for s in plan["samples"][first:stop]) * len(SETTINGS)
    print(max(0, stop - first), "new pairs,", cost, "micros reserved if run")
    if not paid:
        return summarize(turns, pairs)
    if not os.environ.get("DEEPGRAM_API_KEY"):
        raise ValueError("Set DEEPGRAM_API_KEY before paid capture")
    if not resume:
        output.mkdir(parents=True, exist_ok=False)
        with schedule.open("x") as file:
            durable(file, plan)
        log.touch(exist_ok=False)

    failed = False
    with closing(CloudMeter(LEDGER)) as meter, log.open("a") as journal:
        for i in range(first, stop):
            if (
                json.loads(schedule.read_text()) != plan
                or sha(path) != plan["manifest"]
                or sha(path.parent / turns[i]["file"]) != plan["samples"][i]["sha256"]
                or any(sha(ROOT / f) != h for f, h in plan["sources"].items())
            ):
                raise ValueError("Source, plan or audio changed")
            start = dict(plan=signature, index=i + 1, state="started", stamp_ns=time.time_ns())
            durable(journal, dict(**start, sha256=digest(start)))
            pair = await capture(payloads[i], meter)
            result = dict(
                plan=signature, index=i + 1, state="recorded", stamp_ns=time.time_ns(), arms=pair
            )
            durable(journal, dict(**result, sha256=digest(result)))
            print(i + 1, "/", stop, *(r.get("error", "ok") for r in pair.values()), flush=True)
            if any(r.get("error") for r in pair.values()):
                failed = True
                break

    pairs = history(log, signature, len(turns))
    report = dict(plan=signature, records_sha256=sha(log), **summarize(turns, pairs))
    tmp = output / ".summary.tmp"
    with tmp.open("w") as f:
        durable(f, report)
    tmp.replace(output / "summary.json")
    if failed:
        raise RuntimeError("Stopped after a failed pair. Review the sanitized records before resuming.")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, metavar="input")
    parser.add_argument("output", type=Path)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--paid", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    report = asyncio.run(run(**vars(args)))
    if report["attempted"]:
        print(json.dumps(report["arms"], indent=2))


if __name__ == "__main__":
    main()
