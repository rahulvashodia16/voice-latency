"""Exercise diagnostic collection through the same adapters with in-memory traffic."""

import asyncio
import base64
import json

import pytest

from bench import provider_packets as probe
from control.admission import RecordedMeter
from tests.test_voice_streams import Session
from workers.adaptive import Adaptive


def test_allow_list_and_aliases():
    message = dict(type="message", id="private-id", content=[dict(type="output_text", text="Safe.")])
    reasoning = dict(type="reasoning", content="private-thought")
    event = dict(
        type="response.completed", response=dict(output=[message, reasoning], output_text="Safe.", key="private-key")
    )
    info = probe.metadata(event)
    assert "private" not in json.dumps(info)
    assert info["response"]["output_text"] == "Safe."
    delta = probe.metadata(dict(type="response.output_text.delta", delta="Safe.", item_id=message["id"]))
    assert delta["item_id"] == info["response"]["output"][0]["id"]
    assert info["response"]["output"][0]["content"][0]["text"] == delta["delta"]
    assert "delta" not in probe.metadata(dict(type="response.reasoning_text.delta", delta="private"))
    served = probe.speech_packet(dict(audio="AAAAAA==", alignment=dict(chars=["a"], hidden="private")))
    assert served["samples"] == 2 and "private" not in json.dumps(served) and "audio" not in served
    with pytest.raises(ValueError):
        probe.speech_packet(dict(audio="AA=="))


@pytest.mark.asyncio
async def test_dry_run_has_no_files_or_connections(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, "RecordedMeter", None)
    root = tmp_path / "packets"
    await probe.run(root, False)
    assert not root.exists()
    jobs = probe.schedule()
    assert len(jobs) == 9 + len(probe.PROFILES) - 1
    assert {j["profile"] for j in jobs if j["action"] == "response"} == set(probe.PROFILES)
    assert [j["text"] for j in jobs if j["action"] == "regular"] == list(probe.PHRASES)
    assert [j["text"] for j in jobs if j["action"] == "sync"] == list(probe.PHRASES)


@pytest.mark.asyncio
async def test_adapters_preserve_usage_and_actual_pcm(tmp_path, monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "example")
    monkeypatch.setenv("OPENAI_API_KEY", "example")
    trace = probe.Trace()
    with probe.closing(RecordedMeter(tmp_path / "ledger.db", trace)) as meter:
        agent = Adaptive(Session(), trace, dict(cloud_strategy="assisted", eagerness="high"), meter)
        async with agent.llm, agent.speech.channel:
            job = asyncio.create_task(probe.probe_text(agent, probe.QUESTIONS[0]))
            ws = agent.llm.ws
            await ws.sent_count(1)
            s = ws.sent[0]
            output = dict(
                type="message",
                role="assistant",
                status="completed",
                content=[dict(type="output_text", text="June.")],
            )
            ws.put(dict(type="response.output_text.delta", stream_id=s["stream_id"], delta="June."))
            ws.put(
                dict(
                    type="response.completed",
                    stream_id=s["stream_id"],
                    response=dict(
                        status="completed",
                        model=s["model"],
                        output=[output],
                        usage=dict(input_tokens=35, output_tokens=2),
                    ),
                )
            )
            text = await job
            assert text["output"] == "June." and len(text["events"]) == 2
            assert meter.ledger()["openai"]["unresolved"] == 0
            path = tmp_path / "audio.flac"
            job = asyncio.create_task(probe.probe_voice(agent.speech, "Test.", path))
            ws = agent.speech.channel.ws
            await ws.sent_count(4)
            label = ws.sent[0]["context_id"]
            pcm = b"\x02\x05" * 200
            ws.put(dict(audio=base64.b64encode(pcm).decode(), contextId=label))
            ws.put(dict(contextId=label, isFinal=True))
            data = await job
            assert data["samples"] == 200 and data["sha256"] == probe.sha(path)
            assert data["events"][-1]["isFinal"]
            assert probe.sf.read(path, dtype="int16")[0].tobytes() == pcm
            assert meter.total()["elevenlabs"] == (len("Test.") + 2) * 180
