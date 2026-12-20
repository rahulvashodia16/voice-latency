"""Check if silence alignment and decoder-only dither affect narrowband recognition."""

import argparse
import audioop
import io
import json
from pathlib import Path

import numpy as np
import soundfile as sf

from bench.codec_probe import CALLERS, RATE, edits, words
from workers import recognize as stream


# The same alignment rule for every speaker and word. A relative threshold
# avoids using a stored reference mark from the benchmark.
def align(audio, lead_ms):
    if lead_ms is None:
        return audio
    x = np.concatenate(audio)
    first = x[: min(len(x), RATE // 2)]
    hit = np.flatnonzero(np.abs(first) > max(0.006, 0.05 * np.max(np.abs(first))))
    if not len(hit):
        return audio
    shift = int(hit[0]) - lead_ms * 16
    return [x[shift:] if shift >= 0 else np.pad(x, (-shift, 0))]


def examples():
    from scipy.signal import resample_poly

    for scene in ("conversation", "transfer"):
        folder = CALLERS / scene
        for i, t in enumerate(json.loads((folder / "input.json").read_text())["turns"], 1):
            x, sr = sf.read(folder / t["file"], dtype="float32")
            for route in ("clean", "codec"):
                if route == "clean":
                    audio = resample_poly(x, RATE, sr)
                else:
                    phone = (resample_poly(x, 8000, sr).clip(-1, 1) * 32767).astype("<i2")
                    packet = audioop.lin2ulaw(phone.tobytes(), 2)
                    decoded = np.frombuffer(audioop.ulaw2lin(packet, 2), "<i2")
                    audio = resample_poly(decoded.astype(np.float32) / 32768, 2, 1)
                for offset in (0, 8, 16, 24):
                    data = np.pad((audio.clip(-1, 1) * 32767).astype("<i2"), (4800 + 16 * offset, 16000))
                    yield (
                        dict(route=route, scene=scene, turn=i, offset_ms=offset, question=t["text"]),
                        data,
                    )


def prepare(output):
    records = list(examples())
    output.parent.mkdir(parents=True, exist_ok=True)
    np.savez(
        output,
        meta=json.dumps([m for m, x in records]),
        **{str(i): x for i, (m, x) in enumerate(records)},
    )


def screen(source, output, retry=False):
    from pipecat.audio.vad.silero import SileroVADAnalyzer

    model = stream.make_recognizer()
    references = []

    def capture(model, parts):
        result = stream.transcribe(model, parts)
        references.append((list(parts), result))
        return result

    rows = []
    dataset = np.load(source, allow_pickle=False)
    for i, meta in enumerate(json.loads(str(dataset["meta"]))):
        data = dataset[str(i)]
        references.clear()
        vad = SileroVADAnalyzer()
        vad.set_sample_rate(RATE)
        if retry:
            events = list(stream.recognize(io.BytesIO(data.tobytes()), model, vad, 640, recover=True))
            transcript = " ".join(t for e, t in events if e == "end" and t)
            ref = words(meta["question"])
            rows.append(
                dict(
                    **meta,
                    words=len(ref),
                    edits=edits(ref, words(transcript)),
                    recognized=transcript,
                    attempts=sum(e == "retry" for e, t in events),
                    recovered=sum(int(t) for e, t in events if e == "retry"),
                )
            )
            continue
        # Keep the audio supplied at the last quiet pause of the fixed policy.
        events = list(stream.recognize(io.BytesIO(data.tobytes()), model, vad, 640, decoder=capture))
        if [v for ev, v in events if ev == "end"] != [references[-1][1]]:
            raise ValueError("Expected a single utterance")
        ref = words(meta["question"])
        final, original = references[-1]
        for lead, level in SETTINGS:
            signal = align(final, lead)
            if level:
                signal = [stream.dither(np.concatenate(signal), level)]
            response = original if lead is None and not level else stream.transcribe(model, signal)
            rows.append(
                dict(
                    **meta,
                    lead_ms=lead,
                    dither=level,
                    recognized=response,
                    words=len(ref),
                    edits=edits(ref, words(response)),
                )
            )
    if retry:
        for route in ("clean", "codec"):
            selected = [r for r in rows if r["route"] == route]
            print(
                route,
                "attempts, recovered, errors, empty",
                sum(r["attempts"] for r in selected),
                sum(r["recovered"] for r in selected),
                sum(r["edits"] for r in selected),
                sum(not r["recognized"] for r in selected),
            )
    else:
        report(rows)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(rows, indent=2) + "\n")


SETTINGS = [(lead, 0) for lead in (None, 80, 160, 240)] + [
    (lead, n) for n in (1, 8, 32) for lead in (None, 160, 240)
]


def report(rows):
    for route in ("clean", "codec"):
        for lead, level in SETTINGS:
            selected = [
                r for r in rows if r["route"] == route and r["lead_ms"] == lead and r["dither"] == level
            ]
            print(
                route,
                lead,
                level,
                len(selected),
                sum(r["edits"] for r in selected),
                "edits in",
                sum(r["words"] for r in selected),
                "words",
                sum(r["edits"] == 0 for r in selected),
                "exact",
                sum(not r["recognized"] for r in selected),
                "missing",
            )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--from-audio", type=Path)
    cli.add_argument("--retry", action="store_true")
    args = cli.parse_args()
    if args.from_audio:
        screen(args.from_audio, args.output, args.retry)
    else:
        prepare(args.output)
