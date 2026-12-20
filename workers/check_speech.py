"""Optional local second reading of a short uncertain acoustic window.

Only PCM and a fixed model identifier cross this process boundary. The process
has no session history, transcript, answer model, notes or reference data.
"""

import struct
import sys
import time
from pathlib import Path

import numpy as np

from workers.recognize import make_recognizer, transcribe


def decoder(version, threads=3):
    if version == "small":
        return make_recognizer()
    if version not in {"v2", "v3"}:
        raise ValueError("Unknown offline recognizer")
    import sherpa_onnx

    root = Path(".local/models") / ("parakeet-" + version)
    return sherpa_onnx.OfflineRecognizer.from_transducer(
        tokens=str(root / "tokens.txt"),
        encoder=str(root / "encoder.int8.onnx"),
        decoder=str(root / "decoder.int8.onnx"),
        joiner=str(root / "joiner.int8.onnx"),
        model_type="nemo_transducer",
        num_threads=threads,
    )


def serve(version):
    import json

    model = decoder(version)
    print("ready", flush=True)
    inp = sys.stdin.buffer
    while header := inp.read(4):
        (n,) = struct.unpack("<I", header)
        if n < 2 or n % 2 or n > 32_000 * 30:
            raise ValueError("Invalid window")
        pcm = inp.read(n)
        if len(pcm) != n:
            raise EOFError("Short window")
        t = time.perf_counter()
        x = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        text = transcribe(model, [x])
        print(json.dumps(dict(text=text, ms=round((time.perf_counter() - t) * 1000, 2))), flush=True)


if __name__ == "__main__":
    serve(sys.argv[1])
