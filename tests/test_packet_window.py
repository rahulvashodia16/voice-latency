import asyncio
import os
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from workers.adaptive import Adaptive, Audio, Draft, Released
from workers.packet_window import PacketWindow


def test_no_prefill_and_hysteresis():
    trace = MagicMock()
    window = PacketWindow(trace)
    for _ in range(50):
        window.arrive(160)
        assert not window.blocked
    window.arrive(160)
    assert window.blocked
    for _ in range(50):
        window.advance(160)
        assert window.blocked
    window.advance(160)
    assert not window.blocked and not window.pending
    assert [call.args[0] for call in trace.log.call_args_list] == ["mic_backlog", "mic_caught_up"]


@pytest.mark.asyncio
async def test_hard_bound_wakes_waiters_and_never_releases():
    window = PacketWindow(MagicMock())
    for _ in range(window.capacity):
        window.arrive(160)
    wait = asyncio.create_task(window.ready())
    await asyncio.sleep(0)
    assert not wait.done()
    with pytest.raises(asyncio.QueueFull):
        window.arrive(160)
    assert not await asyncio.wait_for(wait, 1)
    window.advance(window.pending)
    assert window.blocked and not await window.ready()


@pytest.fixture
def agent(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test")
    a = Adaptive(
        None,
        MagicMock(),
        dict(cloud_strategy="assisted", worker="livekit", eagerness="high", pcm=True),
        None,
    )
    a.input.send = AsyncMock()
    a.input.force = AsyncMock(return_value=True)
    yield a
    a.clear()


@pytest.mark.asyncio
async def test_deferred_force_gets_the_entire_pause_and_the_later_correction(agent):
    a = agent
    a.active = a.eager = True
    a.words = 4
    a.turn = 4
    a.current_text = "Where is my watch?"
    a.decoded_ms = 100
    for _ in range(72):
        a.packet_window.arrive(160)
    await a.send(bytes(320 * 60))
    a.input.force.assert_not_awaited()
    await a.send((b"\x55\x10" * 8 + b"\x20\xef" * 8) * 120)
    assert not a.packet_window.blocked and a.floor.resumed
    assert a.input.send.await_count == 36
    a.input.force.assert_not_awaited()


@pytest.mark.asyncio
async def test_drained_silence_can_resume_without_changing_pause(agent):
    a = agent
    a.active = a.eager = True
    a.words = 4
    a.turn = 4
    a.current_text = "Where is my watch?"
    a.decoded_ms = 100
    for _ in range(72):
        a.packet_window.arrive(160)
    await a.send(bytes(320 * 70))
    a.input.force.assert_not_awaited()
    await a.send(bytes(320 * 2))
    a.input.force.assert_awaited_once_with(4)


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["continue", "correct", "obsolete", "stop"])
async def test_no_output_or_premature_permission_across_pending_input(agent, decision):
    a = agent
    d = Draft("What color?", "what color", opening="Blue.")
    a.selected = d
    d.allowed.append(d.opening)
    d.generation = "a"
    a.floor.quiet = a.floor.total = 1200
    a.selected_at = asyncio.get_running_loop().time()
    audio = a.audio[d.opening] = Audio(ready=True)
    audio.chunks.put_nowait(b"voice")
    audio.chunks.put_nowait(None)
    for _ in range(65):
        a.packet_window.arrive(160)
    assert not a._can_commit() and not a.permission
    a.permission = True
    a.final = d

    async def collect():
        return [x async for x in a.speak(Released(d.opening, d.generation))]

    playback = asyncio.create_task(collect())
    await asyncio.sleep(0)
    assert not playback.done()
    if decision == "correct":
        a.floor.resumed = True
    if decision == "obsolete":
        a.clear()
    if decision == "stop":
        a.packet_window.abort()
    a.packet_window.advance(65 * 160)
    assert await asyncio.wait_for(playback, 1) == ([b"voice"] if decision == "continue" else [])


@pytest.mark.skipif(os.environ.get("MEDIA_TEST") != "1", reason="uses the installed RTC library")
def test_real_packet_receiver(tmp_path):
    worker = Path(__file__).resolve().parents[1] / "workers/livekit/.venv/bin/python"
    job = subprocess.run(
        [worker, "-m", "bench.mic_burst", tmp_path / "results.json"],
        timeout=60,
        capture_output=True,
        text=True,
    )
    assert job.returncode == 0, job.stderr[-700:]
