"""Isolated streaming Pipecat FP32 probe. One Session per process, one Stream per call.

This module knows nothing about test cases, transcript words, or future bot output.
Public input times are integer ms measured at the end of each frame.
"""

import json
from collections import deque
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns
from typing import NamedTuple

import numpy as np
import onnxruntime as ort

WEIGHT_SHA256 = "3e5d47740e5f75211cc78c5df701be9afe7b76c4115144212a18598766909240"
CONFIG_SHA256 = "db970ffd0367225c0482c962e9b70c6553700582c720e35c3dda551ed31b7073"


def read_verified(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("Unexpected model hash")
    return data


DEFAULT_FOLDER = Path(__file__).resolve().parents[2] / ".local/models/overlap"


class Session:
    def __init__(self, folder=DEFAULT_FOLDER):
        cfg = json.loads(read_verified(folder / "model.json", CONFIG_SHA256))
        weights = read_verified(folder / "backchannel-fp32.onnx", WEIGHT_SHA256)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = opts.inter_op_num_threads = 1
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        opts.add_session_config_entry("session.inter_op.allow_spinning", "0")
        self.net = ort.InferenceSession(weights, sess_options=opts, providers=["CPUExecutionProvider"])
        self.states = cfg["state_names"]
        self.shapes = {s.name: s.shape for s in self.net.get_inputs()}
        if self.shapes.keys() != {"chunk", "bot_state", *self.states}:
            raise ValueError("Unexpected input contract")
        self.outputs = ["intent", "vad", "vap", *(f"{name}_out" for name in self.states)]


class Frame(NamedTuple):
    at: int
    pcm: bytes
    voiced: bool
    playing: bool


class Prediction(NamedTuple):
    at: int
    bc: float
    take: float
    vad: float
    cont: float
    assess: float
    neg: float
    soon: float


@dataclass(slots=True)
class BotClock:
    """Time features for a real playout flag at 20 ms resolution.

    Use zero for an inactive counter. Count onset until stop, gap since a
    >=200 ms pause through brief drops, stop only while inactive. A fresh
    session has no prior output. The replay does not use fillers.
    """

    on_ms: int = 0
    segment_ms: int = 0
    off_ms: int = 0

    def advance(self, playing):
        if playing:
            self.on_ms += 20
            self.segment_ms += 20
            self.off_ms = 0
        else:
            self.off_ms += 20
            self.on_ms = 0
            if self.off_ms >= 200:
                self.segment_ms = 0
            elif self.segment_ms:
                self.segment_ms += 20
        return (
            int(playing),
            min(1, self.on_ms / 5000),
            min(1, self.segment_ms / 5000),
            min(1, self.off_ms / 5000),
            0,
            0,
            0,
            0,
        )


class Stream:
    def __init__(self, session, *, timings=None):
        self.engine = session
        self.bot = BotClock()
        self.state = {name: np.zeros(session.shapes[name], np.float32) for name in session.states}
        self.frames = deque(maxlen=170)
        self.predictions = deque(maxlen=85)
        self.current = 0
        self.timings = timings
        self._pcm = bytearray()
        self._bot = []

    def push(self, frame, *, at_ms, voiced, playing):
        data = bytes(frame)
        if len(data) != 320 or self.current + 10 != at_ms:
            raise ValueError("Discontinuous PCM16 stream, discard pending probe and reset")
        self.current = at_ms
        self.frames.append(Frame(at_ms, data, bool(voiced), bool(playing)))
        self._pcm.extend(data)
        if len(self._pcm) % 640 == 0:
            self._bot.append(self.bot.advance(bool(playing)))
        if len(self._pcm) == 1280:
            self._infer()
            self._pcm.clear()
            self._bot.clear()

    def _infer(self):
        start = perf_counter_ns() if self.timings is not None else None
        chunk = np.frombuffer(self._pcm, "<i2").reshape(1, 640).astype("f") / np.float32(32768.0)
        bot = np.asarray(self._bot, dtype=np.float32).reshape(1, 2, 8)
        feeds = {"chunk": chunk, "bot_state": bot, **self.state}
        intent, vad, vap, *states = self.engine.net.run(self.engine.outputs, feeds)
        self.state = dict(zip(self.engine.states, states, strict=True))
        if not (np.isfinite(intent).all() and np.isfinite(vad).all() and np.isfinite(vap).all()):
            raise ValueError("Non-finite score, abort probe")
        for i in (0, 1):
            c, a, n, t, _ = map(float, intent[0, i])
            self.predictions.append(
                Prediction(
                    self.current - 20 + 20 * i,
                    c + a,
                    n + t,
                    float(vad[0, i]),
                    c,
                    a,
                    n,
                    float(vap[0, i, 1]),
                )
            )
        if self.timings is not None:
            self.timings.append(perf_counter_ns() - start)
