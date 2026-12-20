"""Verify adaptive caller recordings. The same visitor can choose different follow-ups."""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path

import soundfile as sf

from bench.cloud_review import transcribe
from bench.development import sheet
from bench.dialogue import RATE, check, wire
from bench.local_dialogue import returned_pcm
from bench.trial import sha


async def review(path, *, audit=False):
    record = json.loads(path.read_text())
    flac = path.with_suffix(".flac")
    if sha(flac) != record["recording_sha256"]:
        raise ValueError("Wrong receiver recording")
    pcm, rate = sf.read(flac, dtype="int16")
    if rate != RATE or len(pcm) != record["samples"] or pcm.shape[1] != 2:
        raise ValueError("Invalid phone recording")
    try:
        check(pcm, record)
        completed = not record.get("failed")
    except ValueError:
        completed = False
    turns = record["turns"]
    for n, t in enumerate(turns):
        if "sent_frames" in t:
            left, right = t["sent_frames"]
            payload = wire(pcm[left:right, 1])
            if hashlib.sha256(payload).hexdigest() != t["sent_pcmu_sha256"]:
                raise ValueError("Inconsistent audio provided to visitor")
            if n + 1 < len(turns):
                signature = turns[n + 1]["caller_usage"]["received_pcm_sha256"]
                if hashlib.sha256(returned_pcm(payload)).hexdigest() != signature:
                    raise ValueError("The visitor did not receive this audio")
    words = None
    if record.get("strategy", "local") != "local":
        words = await transcribe(path, dict(rate=rate), pcm[:, 1], audit=audit)
        if not path.with_suffix(".audit.json").exists():
            raise ValueError("A provider call still lacks an independent receipt")
    for n in range(3):
        turn = turns[n] if n < len(turns) else None
        heard = ""
        if turn and words:
            s = turn["start_frame"]
            e = turns[n + 1]["start_frame"] if n + 1 < len(turns) else len(pcm)
            heard = " ".join(
                w.get("punctuated_word", w["word"]) for w in words if s <= w["start"] * rate < e
            )
        yield dict(
            run=path.parent.name,
            worker=path.stem,
            model=record["model"],
            strategy=record.get("strategy", "local"),
            short_buffer=record.get("short_buffer", False),
            dialogue_check=completed,
            turn=n + 1,
            asked=bool(turn),
            caller_retry=bool(turn and turn["caller_usage"].get("acoustic_retry")),
            question=turn["question"] if turn else "",
            gap_ms=turn.get("first_audio_ms") if turn else None,
            caller_heard=turns[n + 1]["caller_usage"]["heard"] if n + 1 < len(turns) else "",
            nova_receiver=heard,
            missing_trace=not record.get("recognized"),
            digest=record["recording_sha256"],
        )


async def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("folders", type=Path, nargs="+")
    cli.add_argument(
        "--audit", action="store_true", help="Authorize Nova-3 on missing cloud replies only"
    )
    args = cli.parse_args()
    rows = []
    for folder in args.folders:
        for worker in ("livekit", "pipecat"):
            file = folder / f"{worker}.json"
            async for row in review(file, audit=args.audit):
                rows.append(row)
            print(folder, worker, rows[-1]["dialogue_check"], flush=True)
    sheet(args.output, rows)


if __name__ == "__main__":
    asyncio.run(main())
