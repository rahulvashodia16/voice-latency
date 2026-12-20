"""Offline, causal streaming preview. No primary service or playout authority.

Read only a real 16 kHz PCM stream on stdin. A fresh decoder stream sees
the captured 320 ms onset history once, followed by contiguous 32 ms blocks.
It receives no text, no lookahead padding and no knowledge of clip boundaries.
"""

import argparse
import json
import sys
from collections import deque
from functools import partial
from pathlib import Path

import numpy as np

from scripts.streaming_models import MODELS, RUNTIME, files

DECODERS = {"v2-retry": (176, 3), "v2-long": (560, 3), "nemotron": (560, 1), "zipformer": (560, 1)}
RATE = 16_000
FRAME = 512


def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.bind"}:
        raise RuntimeError("Network disabled for preview replay")


class Online:
    """Drive an RNN-T using exactly the real segmenter's received samples."""

    def __init__(self, raw, model, emit):
        self.raw, self.model, self.emit = raw, model, emit
        self.lead = deque(maxlen=10)
        self.received = 0
        self.stream = None
        self.last = ""
        self.consumed = None

    def read(self, size):
        if size != FRAME * 2:
            raise ValueError("Unexpected frame size")
        block = self.raw.read(size)
        if len(block) == size:
            self.received += FRAME
            if self.stream is None:
                self.lead.append((block, self.received))
            else:
                self.feed(block, self.received)
        return block

    def start(self):
        if self.stream is not None or not self.lead:
            raise ValueError("Unexpected preview onset")
        self.emit("start", "", self.received)
        self.stream = self.model.create_stream()
        self.last = ""
        self.consumed = self.lead[0][1] - FRAME
        while self.lead:
            self.feed(*self.lead.popleft())

    def feed(self, block, sample):
        if self.stream is None or self.consumed + FRAME != sample or sample > self.received:
            raise ValueError("Discontinuous preview audio")
        x = np.frombuffer(block, "<i2").astype(np.float32) / 32768
        self.stream.accept_waveform(RATE, x)
        self.consumed = sample
        while self.model.is_ready(self.stream):
            self.model.decode_stream(self.stream)
            text = self.model.get_result(self.stream).strip()
            if text and text != self.last:
                self.emit("partial", text, sample)
                self.last = text

    def end(self):
        if self.stream is None or self.consumed != self.received:
            raise ValueError("Incomplete segment")
        self.stream = self.consumed = None
        self.last = ""


def run(raw, model, vad, gap, emit):
    from workers.recognize import recognize

    tap = Online(raw, model, emit)
    events = recognize(tap, None, vad, None, question_ms=gap, decoder=lambda *_: "", preview=True)
    for event, _ in events:
        if event == "start":
            tap.start()
        elif event == "end":
            tap.end()


def load_model(name, threads):
    # Process-local import only. The SDK workers and spotter retain their
    # original runtime. Refuse a silent fallback to an earlier decoder.
    sys.path.insert(0, str(RUNTIME))
    import sherpa_onnx

    if sherpa_onnx.__version__ != "1.13.0" or not Path(sherpa_onnx.__file__).resolve().is_relative_to(
        RUNTIME.resolve()
    ):
        raise RuntimeError("Unexpected streaming runtime")
    paths = {part: str(path) for part, _, path, _ in files(name)}
    return sherpa_onnx.OnlineRecognizer.from_transducer(
        **paths,
        provider="cpu",
        sample_rate=RATE,
        num_threads=threads,
        feature_dim=MODELS[name]["feature_dim"],
        decoding_method="greedy_search",
        enable_endpoint_detection=False,
    )


def start(name):
    if name not in DECODERS:
        raise ValueError("Unknown preview mode")
    gap, threads = DECODERS[name]
    if name in MODELS:
        model = load_model(name, threads)
    else:
        from workers.check_speech import decoder

        model = decoder("v2", threads=threads)
    from pipecat.audio.vad.silero import SileroVADAnalyzer

    from workers import recognize

    vad = SileroVADAnalyzer()
    vad.set_sample_rate(RATE)

    def emit(event, text, sample):
        print(json.dumps([event, text, sample]), flush=True)

    print("ready", flush=True)
    if name in MODELS:
        run(sys.stdin.buffer, model, vad, gap, emit)
    else:
        # Same process-private parameter hook as bench.preview_threads.
        recognize.recognize = partial(recognize.recognize, question_ms=gap)
        recognize.private_preview(sys.stdin.buffer, model, vad, sys.stdout, timed=True, retry_empty=True)


if __name__ == "__main__":
    sys.addaudithook(offline)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decoder", choices=DECODERS)
    start(parser.parse_args().decoder)
