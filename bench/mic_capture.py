"""Check a prerecorded virtual microphone at existing offsets. Never move a mark."""

from numbers import Integral

import numpy as np


def verify_clips(mic, clips, starts):
    """Return per-clip PCM differences and count stray samples over the full call.

    Accept only mono PCM16 from the isolated first channel of the Chromium
    recorder. References are the float samples sent to Web Audio at 48 kHz.
    """
    if mic.ndim != 1 or mic.dtype != np.int16 or not len(mic):
        raise ValueError("Expected complete 16-bit microphone track")
    recorded = mic.astype(np.int32)
    details = []
    cursor = outside = 0
    for clip, start in zip(clips, starts, strict=True):
        if not isinstance(start, Integral) or isinstance(start, bool) or start < cursor:
            raise ValueError("Missing or overlapping microphone offsets")
        if clip.ndim != 1 or not len(clip) or not np.isfinite(clip).all() or np.max(np.abs(clip)) > 1:
            raise ValueError("Invalid source samples")
        stop = int(start) + len(clip)
        if stop > len(recorded):
            raise ValueError("Short microphone track")
        outside += int(np.count_nonzero(np.abs(recorded[cursor:start]) > 1))
        ref = np.floor(clip.astype(np.float64) * 32768 + 0.5).clip(-32768, 32767)
        delta = np.abs(recorded[start:stop] - ref)
        details.append(
            dict(mic_changed=int(np.count_nonzero(delta > 1)), mic_max_error=int(delta.max()))
        )
        cursor = stop
    if not details:
        raise ValueError("No source clips")
    outside += int(np.count_nonzero(np.abs(recorded[cursor:]) > 1))
    return details, outside
