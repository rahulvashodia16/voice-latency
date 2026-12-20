"""The reviewer gets only the return track. A recorded failure counts once."""

import asyncio
import io
import json
from unittest.mock import MagicMock

import numpy as np
import pytest
import soundfile as sf

from bench import scribe_audit as audit
from bench.spend import category
from control.budget import CloudMeter

WORD = dict(type="word", text="Fifteen.", start=0.03, end=0.1)


@pytest.fixture
def trial(tmp_path, monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test")
    pcm = np.zeros((48000, 2), dtype=np.int16)
    pcm[:100, 0], pcm[100:200, 1] = 5500, -2100
    path = tmp_path / "call.json"
    sf.write(path.with_suffix(".flac"), pcm, 48000, subtype="PCM_16")
    path.write_text("{}")
    meter = CloudMeter(tmp_path / "db")
    try:
        yield path, pcm[:, 1], meter
    finally:
        meter.close()


def session(result, expected):
    client = MagicMock()
    client.post.return_value.__aenter__.return_value.status = 200
    client.post.return_value.__aenter__.return_value.json.return_value = result
    client.post.side_effect = lambda *a, **kw: expected() or client.post.return_value
    return client


@pytest.mark.asyncio
async def test_receiver_payload_meter_and_resumption(trial):
    path, pcm, meter = trial

    def booked():
        assert meter.total() == {"elevenlabs": 10000}
        assert path.with_suffix(".scribe-start.json").is_file()

    client = session(dict(words=[WORD, dict(type="spacing")]), booked)
    assert await audit.transcribe(client, meter, path, pcm, 48000) == "saved"
    assert await audit.transcribe(client, meter, path, pcm, 48000) == "saved"
    assert meter.total() == {"elevenlabs": 10000}
    assert category("elevenlabs", audit.DETAIL) == "return audio audit"
    client.post.assert_called_once()
    args, kwargs = client.post.call_args
    assert args == ("https://api.elevenlabs.io/v1/speech-to-text",)
    assert kwargs["allow_redirects"] is False
    fields = {header["name"]: value for header, _, value in kwargs["data"]._fields}
    receiver, rate = sf.read(io.BytesIO(fields.pop("file")), dtype="int16")
    assert rate == 48000 and receiver.ndim == 1
    np.testing.assert_array_equal(receiver, pcm)
    assert fields == dict(model_id="scribe_v3", language_code="en", tag_audio_events="false",
                          timestamps_granularity="word")
    item = json.loads(path.with_suffix(".audit.json").read_bytes())
    assert item["words"][0]["word"] == WORD["text"] and len(item["words"]) == 1
    assert item["model"] == "scribe_v3" and "test" not in json.dumps(item)


@pytest.mark.asyncio
@pytest.mark.parametrize("part", ["audio", "transcript", "receipt", "other"])
async def test_binds_both_digests_to_the_file(trial, part):
    path, pcm, meter = trial
    client = session(dict(words=[WORD]), lambda: None)
    await audit.transcribe(client, meter, path, pcm, 48000)
    if part == "audio":
        pcm[100] = 123
    elif part == "transcript":
        path.with_suffix(".audit.json").write_text("{}")
    elif part == "receipt":
        path.with_suffix(".scribe-end.json").write_text("{}")
    else:
        path.with_suffix(".scribe-start.json").unlink()
    with pytest.raises(ValueError):
        await audit.transcribe(client, meter, path, pcm, 48000)
    client.post.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["response", "no_words", "disconnect", "cancel"])
async def test_broken_submission_never_retries(trial, failure):
    path, pcm, meter = trial
    client = session(dict(text="missing", words=[]), lambda: None)
    error = ValueError
    if failure == "response":
        client.post.return_value.__aenter__.return_value.status = 503
        error = RuntimeError
    elif failure == "disconnect":
        error = TimeoutError
        client.post.side_effect = error
    elif failure == "cancel":
        error = asyncio.CancelledError
        client.post.side_effect = error
    with pytest.raises(error):
        await audit.transcribe(client, meter, path, pcm, 48000)
    state = await audit.transcribe(client, meter, path, pcm, 48000)
    assert state == ("interrupted" if failure == "cancel" else "failed")
    assert meter.total() == {"elevenlabs": 10000}
    assert not path.with_suffix(".audit.json").exists()
    client.post.assert_called_once()


@pytest.mark.asyncio
async def test_refused_charge_cannot_send(trial):
    path, pcm, meter = trial
    meter.reserve("elevenlabs", 49_990_000, "existing")
    client = MagicMock()
    with pytest.raises(RuntimeError, match="limit"):
        await audit.transcribe(client, meter, path, pcm, 48000)
    client.post.assert_not_called()
    assert not path.with_suffix(".scribe-start.json").exists()


@pytest.mark.parametrize("items", [
    None, {}, [None], [dict(type="word")], [dict(WORD, start=-1)], [dict(WORD, end=False)],
    [dict(WORD, text="")], [dict(WORD, type="other")], [dict(WORD, end=1.2)],
    [dict(WORD, start=float("nan"))], [dict(WORD, end=0.01)], [WORD, dict(WORD, start=0)],
])
def test_invalid_evidence_cannot_issue_a_receipt(items):
    with pytest.raises(ValueError):
        audit.normalized(items, 1)

