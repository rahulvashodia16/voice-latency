"""Synthesize only slide narration in the existing offline speech environment."""

import json
import sys
from pathlib import Path

import numpy as np
import ptts
import soundfile as sf


def speak(path):
    ptts.set_num_threads(2)
    model = ptts.TTS(".local/models/phonon", lang="en", device="cpu", quant="q8_0")
    for key, text in json.loads(path.read_text()).items():
        out = path.parent / f"{key}.wav"
        if out.exists():
            continue
        clean = (
            text.replace("LiveKit", "Lyve Kit")
            .replace("Pipecat", "Pipe cat")
            .replace("WebRTC", "Web R T C")
            .replace("SIP", "sip")
        )
        x = model.synth(clean)
        audible = np.flatnonzero(np.abs(x) > 0.005)
        if not len(audible):
            raise ValueError(f"No narration for {key}")
        pcm = x[max(0, audible[0] - 720) : audible[-1] + 1200]
        sf.write(out, pcm * (0.85 / max(abs(pcm).max(), 0.01)), model.sample_rate, subtype="PCM_16")


if __name__ == "__main__":
    speak(Path(sys.argv[1]))
