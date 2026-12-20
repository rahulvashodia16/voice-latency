"""Isolated transcription for the AI visitor. Stdin contains only returned 16 kHz PCM."""

import json
import struct
import sys

import numpy as np

from workers.recognize import dither, make_recognizer, transcribe


def hear(model, samples):
    """One independent acoustic retry on a nonempty signal. No answer text."""
    text = transcribe(model, [samples])
    retry = False
    if not text and (np.abs(samples) > 0.01).sum() >= 160:
        retry = True
        text = transcribe(model, [dither(samples)])
    return dict(text=text, retry=retry)


def main():
    model = make_recognizer()
    print("ready", flush=True)
    stream = sys.stdin.buffer
    while header := stream.read(4):
        (n,) = struct.unpack("<I", header)
        if not 0 < n <= 16000 * 2 * 90 or n % 2:
            raise ValueError("Invalid response length")
        raw = stream.read(n)
        if len(raw) != n:
            raise EOFError("Missing audio")
        samples = np.frombuffer(raw, "<i2").astype(np.float32) / 32768
        print(json.dumps(hear(model, samples)), flush=True)


if __name__ == "__main__":
    main()
