import io

import numpy as np
import pytest
import soundfile as sf

from bench.ami_actions import pcm16


def wav(samples, rate=16000, subtype="FLOAT"):
    out = io.BytesIO()
    sf.write(out, samples, rate, subtype=subtype, format="WAV")
    return out.getvalue()


@pytest.mark.parametrize("subtype", ["PCM_16", "FLOAT", "DOUBLE"])
def test_converting_mono_samples_preserves_amplitude(subtype):
    values = np.arange(-32768, 32768, dtype="<i2")
    source = values.astype(np.float32) / 32768
    np.testing.assert_array_equal(pcm16(wav(source, subtype=subtype)), values)


def test_clipping_avoids_sign_reversal():
    np.testing.assert_array_equal(pcm16(wav(np.array([-1.2, 1.2]))), [-32768, 32767])


def test_reject_wrong_microphone():
    for blob in [wav(np.zeros((1024, 2))), wav(np.zeros(100), 8000), wav(np.array([np.nan]))]:
        with pytest.raises(ValueError):
            pcm16(blob)
