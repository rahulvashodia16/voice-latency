"""Pause changes must reach the current audio path and stay inside the owning call."""

import asyncio
import io
import socket
from types import SimpleNamespace

import aiohttp
import numpy as np
import pytest

from control.app import configure
from control.rooms import Lab
from control.site import Site
from workers.local import LocalAudio
from workers.recognize import WAIT_MS, recognize


def test_live_changes_follow_real_samples_without_restarting_recognition():
    voice = np.full(512, 6800, dtype="<i2").tobytes()
    silence = bytes(1024)
    mic = io.BytesIO((voice * 6 + silence * 22) * 3)
    vad = SimpleNamespace(voice_confidence=lambda x: 0.9 if x == voice else 0.0)
    a, b = socket.socketpair(type=socket.SOCK_DGRAM)
    with a, b:
        b.setblocking(False)
        audio = LocalAudio(None, None, a)
        ends, acks = [], []
        levels = iter(["low", "medium", "high"])
        for event, value in recognize(
            mic, None, vad, None, controls=b, decoder=lambda *_: "Can you hear me?"
        ):
            if event == "start":
                audio.change_pause(next(levels), str(len(ends)))
            if event == "pause_applied":
                acks.append(value)
            if event == "end":
                ends.append(mic.tell() // 1024)
        assert ends == [6 + 20, 28 + 6 + 8, 56 + 6 + 6]
        assert acks == [
            dict(level=k, request_id=str(i), pause_ms=WAIT_MS[k])
            for i, k in enumerate(("low", "medium", "high"))
        ]


@pytest.mark.asyncio
async def test_change_requires_current_room_and_correlated_ack():
    lab = Lab(interactive=True, local=True)
    lab.active_info = dict(clip="mic", session_id="my-room")
    calls = []

    async def send(message):
        calls.append(message)
        lab.active.events.append(
            dict(event="pause_applied", level="medium", request_id="wrong", pause_ms=111)
        )
        asyncio.get_running_loop().call_later(
            0.025,
            lab.active.events.append,
            dict(
                event="pause_applied",
                level=message["level"],
                request_id=message["request_id"],
                pause_ms=248,
            ),
        )

    lab.active = SimpleNamespace(send=send, events=[], task=asyncio.current_task())
    site = Site()
    configure(site, lab)
    try:
        async with site, aiohttp.ClientSession() as session:

            async def request(room="my-room", level="medium", origin=site.url):
                return await session.post(
                    site.url + "/api/pause",
                    headers={"Origin": origin},
                    json=dict(room=room, level=level),
                )

            assert (await request(room="previous-room")).status == 410
            assert (await request(level="instant")).status == 400
            assert (await request(origin="https://unrelated.example")).status == 403
            assert calls == []
            response = await request()
            assert await response.json() == dict(level="medium", pause_ms=248)
            assert len(calls) == 1
            lab.active_info["reason"] = "Stopped"
            assert (await request()).status == 410
    finally:
        lab.budget.close()


def test_restore_adaptive_after_fixed_setting():
    voice = np.full(512, 6700, dtype="<i2").tobytes()
    silence = bytes(1024)
    mic = io.BytesIO((voice * 8 + silence * 22) * 2)
    vad = SimpleNamespace(voice_confidence=lambda x: 0.9 if x == voice else 0.0)
    responses = iter(["I changed my mind.", "Can you repeat that?"])
    a, b = socket.socketpair(type=socket.SOCK_DGRAM)
    with a, b:
        b.setblocking(False)
        audio = LocalAudio(None, None, a)
        audio.change_pause("adaptive", "restore")
        ends = [
            mic.tell() // 1024
            for k, _ in recognize(mic, None, vad, 640, controls=b, decoder=lambda *_: next(responses))
            if k == "end"
        ]
        assert ends == [8 + 18, 30 + 8 + 6]
