"""Independent Scribe transcription of serialized development returns only."""

import argparse
import asyncio
import hashlib
import io
import json
import math
import os
from contextlib import closing, nullcontext
from pathlib import Path

import aiohttp
import soundfile as sf

from bench.cloud_review import check, journal_paths
from bench.paired import controller_lock
from bench.trial import durable, sha
from control.budget import CloudMeter
from workers.cloud import LEDGER

MODEL = "scribe_v3"
ENDPOINT = "https://api.elevenlabs.io/v1/speech-to-text"
DETAIL = "scribe_v3 return audit"
MICROS_PER_MINUTE = 10_000


def normalized(items, duration):
    if not isinstance(items, list):
        raise ValueError("Missing word list")
    result = []
    for item in items:
        if not isinstance(item, dict) or item.get("type") not in ("word", "spacing", "audio_event"):
            raise ValueError("Malformed transcription")
        if item["type"] == "spacing":
            continue
        text, start, end = (item.get(k) for k in ("text", "start", "end"))
        if not (
            isinstance(text, str) and text.strip()
            and type(start) in (int, float) and type(end) in (int, float)
            and 0 <= start <= end <= duration + 0.1
            and (not result or start >= result[-1]["start"])
        ):
            raise ValueError("Malformed or reordered word")
        result.append(dict(word=text, start=start, end=end, type=item["type"]))
    return result


def stamp(path, reply, rate):
    if rate != 48000 or reply.dtype != "int16" or reply.ndim != 1 or len(reply) < rate // 10:
        raise ValueError("Expected a 48 kHz PCM16 return")
    return dict(
        recording=sha(path.with_suffix(".flac")),
        sha256=hashlib.sha256(reply.tobytes()).hexdigest(),
        model=MODEL, samples=len(reply), rate=rate,
        micros=math.ceil(len(reply) / (60 * rate)) * MICROS_PER_MINUTE,
    )


def write(path, row):
    with path.open("x") as f:
        durable(f, row)


def verify(path, expected):
    start, end, audit = (path.with_suffix(s) for s in (".scribe-start.json", ".scribe-end.json", ".audit.json"))
    if not start.exists():
        if audit.exists() or end.exists():
            raise ValueError("Cannot replace or adopt another transcript")
        return "new"
    if json.loads(start.read_bytes()) != expected:
        raise ValueError("Another request occupies this slot")
    if not end.exists():
        if audit.exists():
            raise ValueError("Transcript lacks a receipt")
        return "interrupted"
    receipt = json.loads(end.read_bytes())
    if receipt.get("state") == "failed" and not audit.exists():
        return "failed"
    if not audit.is_file() or receipt != {"state": "saved", "digest": sha(audit)}:
        raise ValueError("Changed return transcript")
    body = json.loads(audit.read_bytes())
    duration = expected["samples"] / expected["rate"]
    if body != {**expected, "words": normalized(body["source_words"], duration), "source_words": body["source_words"]}:
        raise ValueError("Transcript identity changed")
    return "saved"


def form(reply, rate):
    data = io.BytesIO()
    sf.write(data, reply, rate, format="FLAC", subtype="PCM_16")
    fields = aiohttp.FormData()
    for key, value in (
        ("model_id", MODEL), ("timestamps_granularity", "word"),
        ("language_code", "en"), ("tag_audio_events", "false"),
    ):
        fields.add_field(key, value)
    fields.add_field("file", data.getvalue(), filename="return.flac", content_type="audio/flac")
    return fields


async def transcribe(session, meter, path, reply, rate):
    # A prior charge, even on failure, can never be repeated by resuming.
    meta = stamp(path, reply, rate)
    status = verify(path, meta)
    if status != "new":
        return status
    headers = {"xi-api-key": os.environ["ELEVENLABS_API_KEY"]}
    body = form(reply, rate)
    meter.reserve("elevenlabs", meta["micros"], DETAIL)
    write(path.with_suffix(".scribe-start.json"), meta)
    end = path.with_suffix(".scribe-end.json")
    try:
        async with session.post(ENDPOINT, data=body, headers=headers, allow_redirects=False) as result:
            if result.status != 200:
                raise RuntimeError(f"Scribe returned {result.status}")
            response = await result.json()
        if not isinstance(response, dict):
            raise ValueError("Expected a single transcript")
        items = response.get("words")
        words = normalized(items, len(reply) / rate)
        if not words and str(response.get("text") or "").strip():
            raise ValueError("Transcript missing its words")
    except Exception as exc:
        write(end, {"state": "failed", "kind": type(exc).__name__})
        raise
    audit = path.with_suffix(".audit.json")
    write(audit, dict(**meta, words=words, source_words=items))
    write(end, {"state": "saved", "digest": sha(audit)})
    return verify(path, meta)


async def run(args):
    with controller_lock(LEDGER.parent):
        files = list(journal_paths(args.folders, args.manifest))
        if not files:
            raise ValueError("No completed recordings")
        charged = count = 0
        with closing(CloudMeter(LEDGER)) if args.paid else nullcontext() as meter:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as session:
                for idx, path in enumerate(files, 1):
                    trial, reply = check(path, args.manifest)
                    meta = stamp(path, reply, trial["rate"])
                    state = verify(path, meta)
                    if state == "new" and args.paid:
                        state = await transcribe(session, meter, path, reply, trial["rate"])
                    if state != "new":
                        charged += meta["micros"]
                    count += state == "saved"
                    print(idx, len(files), state, flush=True)
        print(json.dumps(dict(offers=len(files), complete=count, reserved_micros=charged)))
        if count != len(files):
            raise SystemExit(1)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("manifest", type=Path)
    cli.add_argument("folders", nargs="+", type=Path)
    cli.add_argument("--paid", action="store_true")
    asyncio.run(run(cli.parse_args()))
