import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from bench.tier_screen import schedule
from control.budget import CloudMeter
from control.rooms import Lab
from workers.cloud import Channel, Cloud, phrase_ready
from workers.tiers import PROFILES, charge, request_body


def test_only_requested_profiles_and_stable_pairing(monkeypatch):
    data = list(schedule())
    assert len(PROFILES) == 8
    assert len({(r[0], r[1]) for r in data}) == len(data) == 328
    for i in range(0, len(data), 8):
        assert len({json.dumps(row[1:]) for row in data[i : i + 8]}) == 1
        assert {row[0] for row in data[i : i + 8]} == PROFILES.keys()
    for profile, (model, tier) in PROFILES.items():
        body = request_body(profile, [])
        assert (body["model"], body["service_tier"]) == (model, tier)
        assert body["reasoning"]["effort"] == ("none" if profile.startswith("luna") else "low")
        assert not body["store"]
    monkeypatch.setenv("VOICE_ANSWER_PROFILE", "luna-ultrafast")
    with pytest.raises(ValueError, match="answer profile"):
        Lab(cloud=True, paid=True, interactive=True)
    monkeypatch.setenv("VOICE_ANSWER_PROFILE", "sol-fast")
    assert Lab(cloud=True, paid=True, interactive=True).answer_profile == "sol-fast"


def test_speakable_unit():
    assert phrase_ready("Good news.", True)
    assert phrase_ready("Your first step is,", True)
    assert not phrase_ready("Your first step is,", False)
    assert not phrase_ready("About 2.", True)
    assert not phrase_ready("For example,", True)


def test_reservations_settle_once_only_on_valid_usage(tmp_path, monkeypatch):
    monkeypatch.setattr("workers.tiers.time.time", lambda: 1803859199)
    meter = CloudMeter(tmp_path / "ledger")
    record = {}
    body = request_body("astra-ultrafast", [])
    receipt = charge(meter, body, record.update)
    full = meter.total()["openai"]
    assert full == (len(json.dumps(body)) + 256) * 30 + 256 * 120
    receipt({"type": "response.failed"})
    assert meter.total()["openai"] == full
    entry = dict(
        type="response.completed",
        response=dict(
            model=body["model"], service_tier="default", usage={"input_tokens": 120, "output_tokens": 9}
        ),
    )
    second = charge(meter, body, record.update)
    second(entry)
    assert record["requested"] == "ultrafast" and record["tier"] == "default"
    assert meter.total()["openai"] == full + 120 * 30 + 9 * 120
    entry["response"]["usage"]["output_tokens"] = 1
    second(entry)
    assert meter.total()["openai"] == full + 120 * 30 + 9 * 120
    monkeypatch.setattr("workers.tiers.time.time", lambda: 1803859200)
    charge(meter, body, record.update)({"type": "response.completed", "response": {}})
    assert meter.total()["openai"] == 3 * full + 120 * 30 + 9 * 120
    with pytest.raises(ValueError):
        charge(meter, request_body("sol-fast", ["X" * 100_000]), record.update)
    meter.close()


@pytest.mark.asyncio
async def test_classifier_unchanged_and_dropped_draft_still_receipted(monkeypatch, tmp_path):
    for name in ("OPENAI_API_KEY", "ELEVENLABS_API_KEY"):
        monkeypatch.setenv(name, "test")
    meter = CloudMeter(tmp_path / "ledger")
    trace = MagicMock()
    cloud = Cloud(None, trace, {"eagerness": "high", "answer_profile": "astra-fast"}, meter)
    assert cloud.model == "gpt-6.2-astra"
    stream = Channel(None, "openai", "", {})
    stream.connect = AsyncMock()
    stream.ws = MagicMock()
    stream.ws.send_json = AsyncMock()
    stream.ws.close = AsyncMock()
    answer = cloud.tokens([], "Please help?", stream)
    intent = cloud.tokens([], "Please help?", stream, intent=True)
    tasks = [asyncio.create_task(anext(it)) for it in (answer, intent)]
    await asyncio.sleep(0)
    requests = [call.args[0] for call in stream.ws.send_json.call_args_list]
    assert [x["model"] for x in requests] == ["gpt-6.2-astra", "gpt-6-luna"]
    assert [x["service_tier"] for x in requests] == ["fast", "default"]
    tasks[0].cancel()
    with pytest.raises(asyncio.CancelledError):
        await tasks[0]
    messages = []
    for req in reversed(requests):
        message = MagicMock()
        message.json.return_value = dict(
            stream_id=req["stream_id"],
            type="response.completed",
            response=dict(
                model=req["model"],
                service_tier=req["service_tier"],
                usage=dict(input_tokens=200, output_tokens=10),
            ),
        )
        messages.append(message)
    stream.ws.__aiter__.return_value = messages
    await stream.receive()
    with pytest.raises(StopAsyncIteration):
        await tasks[1]
    assert not stream.pending
    assert [c.kwargs["intent"] for c in trace.log.call_args_list] == [True, False]
    assert meter.total()["openai"] == 30 + 2 * (200 * 10 + 10 * 40)
    meter.close()


def test_archive_cannot_override_freeze(tmp_path):
    import zipfile

    from bench.cloud_score import check_freeze

    frozen = {"targets": [], "sha256": {"workers/cloud.py": "0" * 64}}
    (tmp_path / "freeze.json").write_text(json.dumps(frozen))
    with zipfile.ZipFile(tmp_path / "v23-source.zip", "w") as archive:
        archive.writestr("workers/cloud.py", "different engine")
    with pytest.raises(ValueError, match="Changed since measurement"):
        check_freeze(tmp_path, {})


def test_wrong_requested_tier_rejected():
    from bench.cloud_score import verify_trace

    trial = dict(
        events=[{"event": "config"}, {"event": "usage", "intent": False, "requested": "fast"}],
        variant={"answer_profile": "sol-ultrafast"},
    )
    with pytest.raises(ValueError, match="answer profile"):
        verify_trace(trial, profile="sol-ultrafast")


@pytest.mark.asyncio
async def test_review_upload_preserves_receiver_samples(monkeypatch, tmp_path):
    import io

    import numpy as np
    import soundfile as sf

    from bench import cloud_review

    monkeypatch.setattr(cloud_review, "LEDGER", tmp_path / "meter")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "mock")
    connection = MagicMock()
    reply = np.arange(-12000, 12000, dtype="int16")
    post = MagicMock()
    connection.return_value.__aenter__.return_value.post = post
    response = post.return_value.__aenter__.return_value
    response.status = 200
    response.json = AsyncMock(
        return_value={"results": {"channels": [{"alternatives": [{"words": []}]}]}}
    )
    monkeypatch.setattr(cloud_review.aiohttp, "ClientSession", connection)
    await cloud_review.transcribe(tmp_path / "call.json", {"rate": 48000}, reply, audit=True)
    sent = post.call_args.kwargs
    audio, rate = sf.read(io.BytesIO(sent["data"]), dtype="int16")
    assert sent["headers"]["Content-Type"] == "audio/flac"
    assert rate == 48000 and np.array_equal(audio, reply)


def test_losing_response_cannot_confirm_spoken_tier():
    from bench.tier_results import confirmed_replies

    events = [
        dict(event="final", text="A question?"),
        dict(event="draft_result", text="Answer.", prompt="A question", backup=True, ns=10),
        dict(event="answer", text="Answer. "),
        dict(
            event="usage",
            model="gpt-6.2-sol",
            tier="fast",
            prompt="A question",
            backup=False,
            ns=9,
            intent=False,
            status="response.completed",
        ),
    ]
    assert confirmed_replies(events, "sol-fast") == 0
    events[-1]["backup"] = True
    assert confirmed_replies(events, "sol-fast") == 1
    assert confirmed_replies(events, "sol-ultrafast") == 0
    assert confirmed_replies(events + events[-1:], "sol-fast") == 0


def test_clean_diagnostic_only_swaps_last_transcript():
    from bench.tier_screen import words_only

    initial = {(p, q): (ref, m) for p, q, ref, m in schedule()}
    clean = list(schedule(clean=True))
    assert len(clean) == 56
    for p, q, ref, msgs in clean:
        previous_ref, original = initial[p, q]
        assert ref == previous_ref == msgs[-1]["content"]
        assert msgs[:-1] == original[:-1]
        assert words_only(original[-1]["content"]) != words_only(ref)


def test_tier_evidence_reproduces_all_planned_comparisons():
    from bench.tier_results import recognition_check, records, text_scores, voice_scores

    def as_table(rows):
        return [{k: str(v) for k, v in r.items()} for r in rows]

    assert recognition_check()["pairs"] == 56
    assert as_table(sorted(text_scores(), key=lambda r: r["profile"])) == records("text-summary.csv")
    voice = list(voice_scores())
    assert as_table(voice) == records("voice-summary.csv")
    assert {(r["route"], r["profile"]) for r in voice} == {
        (route, profile) for route in ("WebRTC", "SIP") for profile in PROFILES
    }
    for row in voice:
        assert row["attempts"] == 20
        assert row["fast_and_correct"] == row["livekit_hits"] + row["pipecat_hits"]
        assert 0 <= row["fast_and_correct"] <= min(row["fast"], row["correct"])
