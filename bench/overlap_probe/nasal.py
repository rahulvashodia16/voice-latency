"""Frozen NumPy-only conservative falling hum and pitch screens."""

import numpy as np

_WINDOW = np.hanning(640)
_LAGS = np.arange(39, 252)


def _falling(z):
    """Normalized autocorrelation. Prefer the first sufficiently strong peak."""
    ac = np.fft.irfft(abs(np.fft.rfft(z, n=1024)) ** 2, n=1024)[:, _LAGS]
    energy = np.cumsum(z * z, axis=1)
    overlap = energy[:, -1:] - energy[:, _LAGS - 1] + energy[:, -1 - _LAGS]
    ac *= 2 / np.maximum(overlap, 1)
    corr = ac[:, 1:-1]
    strong = corr >= np.maximum(0.70, 0.87 * corr.max(1, keepdims=True))
    peak = strong & (corr > ac[:, :-2]) & (corr >= ac[:, 2:])
    good = peak.any(1)
    if good.mean() < 0.72 or good[-4:].sum() < 2:
        return False
    pitch = 16000 / (40 + peak[good].argmax(1))
    n = max(3, len(pitch) // 4)
    return bool(
        np.median(pitch[:n]) > 1.10 * np.median(pitch[-n:])
        and np.median(pitch[-3:]) < 1.07 * np.median(pitch[-7:-3])
    )


def _nasal(pcm, *, final):
    """Inspect the entire episode, including consonant attacks and weak tails."""
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float64)
    if np.abs(x).max() >= 32600:
        return False
    z = np.lib.stride_tricks.sliding_window_view(x, 640)[::160]
    z = z - z.mean(1, keepdims=True)
    p = abs(np.fft.rfft(z * _WINDOW)) ** 2
    # 25 Hz per bin. Above the nasal murmur, ordinary vowels and bursts
    # usually put considerably more energy in these frequency ranges.
    energy = p[:, 2:].sum(1)
    loudest = energy.max()
    strong = np.flatnonzero(energy >= 0.016 * loudest)
    if loudest <= 0 or len(strong) < (12 if final else 4):
        return False
    # Avoid multiple gestures, including an interrupted nasal denial.
    if np.diff(strong).max() > 5:
        return False
    nuclei = np.flatnonzero(energy >= 0.125 * loudest)
    if energy[nuclei[0] : nuclei[-1] + 1].min() < 0.006 * loudest:
        return False
    power = energy[strong].sum()
    # Require weak oral formants throughout. A short prefix can only justify
    # continuing a reversible pause, so its limits are somewhat looser.
    if (
        p[strong, 19:].sum() > (0.010 if final else 0.032) * power
        or p[:, 15:36].sum(1).max() > (0.020 if final else 0.050) * loudest
        or p[:, 58:].sum(1).max() > (0.005 if final else 0.010) * loudest
    ):
        return False
    if not final:
        return True
    # The ending must stay concentrated at low frequencies.
    tail = strong[-max(6, len(strong) // 3) :]
    if p[tail, 15:].sum() > 0.025 * energy[tail].sum():
        return False
    return _falling(z[strong])
