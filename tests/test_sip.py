import asyncio
import json
import os
import struct

import pytest

from bench.fixtures import FIXTURES
from bench.peer import Peer
from bench.phone import ROUTES, schedule
from bench.sip import Bridge, audio_packet, database, digest_header
from control.rooms import Lab


def test_pc_mu_payload_with_csrc_extension_padding_and_marker():
    payload = bytes([255]) * 160
    head = struct.pack("!BBHII", 0xB1, 0x80, 1143, 9067, 5)
    body = bytes(4) + struct.pack("!HH", 12, 1) + bytes(4) + payload + bytes([0, 2])
    assert audio_packet(head + body) == (1143, payload)
    assert audio_packet(b"short") is None
    assert audio_packet(head[:1] + bytes([101]) + head[2:] + body) is None
    assert audio_packet(head + bytes(4)) is None


def test_sip_auth_does_not_send_the_password():
    h = digest_header(
        'Digest realm="loopback", nonce="test", algorithm=MD5',
        "sip:8001@127.0.0.1",
        "local-test",
        "local-only-example",
    )
    assert 'username="local-test"' in h and "local-only-example" not in h
    assert 'response="' in h


def test_number_free_sip_has_matched_controls():
    cases = schedule({"livekit": "B2", "pipecat": "B1"}, routes=(*ROUTES, "sip"))
    assert len(cases) == 160 and sum(c["route"] == "sip" for c in cases) == 40


@pytest.mark.asyncio
@pytest.mark.skipif(os.getenv("SIP_TEST") != "1", reason="requires the optional local SIP bridge")
async def test_hangup_during_audio_disconnects_the_sip_participant():
    async with database() as redis, Lab(redis=redis) as lab, Bridge(lab) as bridge:
        name = "hangup"
        info = dict(room=name, url=lab.url, token=lab.token(name, "probe"))
        end = json.loads((FIXTURES / "index.json").read_text())["dev-short-01"]["end"]
        task = asyncio.create_task(bridge.capture(info, "dev-short-01", end))
        try:
            async with Peer(info) as peer:
                left = asyncio.Event()
                peer.room.on("participant_disconnected", lambda participant: left.set())
                assert list(peer.room.remote_participants) == [lab.caller_identity]
                await asyncio.wait_for(anext(peer.stream), 3)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                await asyncio.wait_for(left.wait(), 4)
                assert not peer.room.remote_participants
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
