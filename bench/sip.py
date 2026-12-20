"""Number-free SIP integration. Both signaling and media are restricted to localhost."""

from __future__ import annotations

import argparse
import asyncio
import audioop
import hashlib
import json
import re
import secrets
import socket
import struct
import time
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from urllib.request import parse_http_list, parse_keqv_list

import numpy as np
import soundfile as sf
from livekit import api

from bench.fixtures import FIXTURES
from bench.network import Link, Receiver, VoiceClock
from bench.peer import Peer
from bench.phone import ROUTES, Phone, read_clip, schedule, wait_until
from bench.run import OUT, execute, save_json
from bench.scoring import speech_regions
from control.ports import signaling_port
from control.rooms import LOCAL, Lab, child_env, port, terminate

IP = "127.0.0.1"
CALLER = "7001"
EXTENSION = "8001"


async def ready(process, p):
    for _ in range(100):
        if process.returncode is not None:
            raise RuntimeError("Service exited. Check the private SIP diagnostics.")
        try:
            _, writer = await asyncio.open_connection(IP, p)
            writer.close()
            await writer.wait_closed()
            return
        except ConnectionRefusedError:
            await asyncio.sleep(0.05)
    raise TimeoutError("Local service unavailable")


@asynccontextmanager
async def database():
    (LOCAL / "log").mkdir(parents=True, exist_ok=True)
    p = port()
    password = secrets.token_hex(24)
    with (LOCAL / "log" / "redis.log").open("ab") as log:
        db = await asyncio.create_subprocess_exec(
            "redis-server",
            "-",
            cwd=LOCAL,
            env=child_env(),
            stdin=asyncio.subprocess.PIPE,
            stdout=log,
            stderr=log,
        )
    try:
        db.stdin.write(
            f'bind {IP}\nport {p}\nprotected-mode yes\nsave ""\nappendonly no\nrequirepass {password}\n'.encode()
        )
        await db.stdin.drain()
        db.stdin.close()
        await ready(db, p)
        yield dict(address=f"{IP}:{p}", password=password)
    finally:
        await terminate(db)


def channel():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((IP, 0))
    sock.setblocking(False)
    return sock


def digest_header(challenge, uri, user, password):
    fields = parse_keqv_list(parse_http_list(challenge.removeprefix("Digest ")))
    if fields.get("algorithm", "MD5") != "MD5" or fields.get("qop"):
        raise ValueError("Unexpected loopback SIP challenge")

    def digest(s):
        return hashlib.md5(s.encode(), usedforsecurity=False).hexdigest()

    realm, nonce = fields["realm"], fields["nonce"]
    a = digest(f"{user}:{realm}:{password}")
    b = digest(f"INVITE:{uri}")
    answer = digest(f"{a}:{nonce}:{b}")
    return (
        f'Digest username="{user}", realm="{realm}", nonce="{nonce}", uri="{uri}", '
        f'response="{answer}", algorithm=MD5'
    )


def audio_packet(packet):
    if len(packet) < 12 or packet[0] >> 6 != 2 or packet[1] & 127:
        return None
    flags = packet[0]
    pos = 12 + 4 * (flags & 15)
    if flags & 16:
        if pos + 4 > len(packet):
            return None
        pos += 4 + 4 * int.from_bytes(packet[pos + 2 : pos + 4], "big")
    stop = len(packet) - (packet[-1] if flags & 32 else 0)
    if not 0 < stop - pos <= 1600:
        return None
    return int.from_bytes(packet[2:4], "big"), packet[pos:stop]


class Call:
    """A single authenticated UDP dialog. The destination is always this test's own bridge."""

    def __init__(self, bridge):
        self.bridge = bridge
        self.sig = channel()
        self.rtp = channel()
        self.sig.connect((IP, bridge.port))
        self.local = f"{IP}:{self.sig.getsockname()[1]}"
        self.uri = f"sip:{EXTENSION}@{IP}:{bridge.port}"
        self.origin = f"<sip:{CALLER}@{IP}>;tag={secrets.token_hex(6)}"
        self.id = secrets.token_hex(12)
        self.answered = False
        self.remote = f"<{self.uri}>"
        self.stats = dict(
            codec="PCMU",
            sample_rate=8000,
            frame_ms=20,
            auth=False,
            up=0,
            down=0,
            missing_sequences=0,
            bye_ok=False,
            received_sizes={},
        )

    async def send(self, method, seq, *, body="", auth="", to=None):
        head = [
            f"{method} {self.uri} SIP/2.0",
            f"Via: SIP/2.0/UDP {self.local};branch=z9hG4bK{secrets.token_hex(7)};rport",
            "Max-Forwards: 10",
            f"From: {self.origin}",
            f"To: {to or self.remote}",
            f"Call-ID: {self.id}",
            f"CSeq: {seq} {method}",
            f"Contact: <sip:{CALLER}@{self.local}>",
        ]
        if auth:
            head.append("Proxy-Authorization: " + auth)
        if body:
            head.append("Content-Type: application/sdp")
        head.extend([f"Content-Length: {len(body.encode())}", "", body])
        await asyncio.get_running_loop().sock_sendall(self.sig, "\r\n".join(head).encode())

    async def response(self, seq):
        while True:
            data = await asyncio.get_running_loop().sock_recv(self.sig, 8192)
            headers, _, body = data.decode().partition("\r\n\r\n")
            top, *rest = headers.split("\r\n")
            fields = {k.lower(): v.strip() for k, _, v in (s.partition(":") for s in rest)}
            if (
                not top.startswith("SIP/2.0 ")
                or fields.get("call-id") != self.id
                or fields.get("cseq") != seq
            ):
                continue
            code = int(top.split()[1])
            if code >= 200:
                return code, fields, body

    async def __aenter__(self):
        offer = (
            f"v=0\r\no=- 1 1 IN IP4 {IP}\r\ns=VoiceTest\r\nc=IN IP4 {IP}\r\nt=0 0\r\n"
            f"m=audio {self.rtp.getsockname()[1]} RTP/AVP 0\r\na=rtpmap:0 PCMU/8000\r\na=ptime:20\r\na=sendrecv\r\n"
        )
        begin = time.monotonic()
        try:
            async with asyncio.timeout(8):
                await self.send("INVITE", 1, body=offer)
                code, headers, _ = await self.response("1 INVITE")
                if code != 407:
                    raise ValueError(f"Expected local SIP authentication, got {code}")
                await self.send("ACK", 1, to=headers["to"])
                auth = digest_header(
                    headers["proxy-authenticate"], self.uri, self.bridge.user, self.bridge.password
                )
                await self.send("INVITE", 2, body=offer, auth=auth)
                code, headers, answer = await self.response("2 INVITE")
                if code != 200:
                    raise ValueError(f"Local SIP setup failed ({code})")
                self.remote = headers["to"]
                await self.send("ACK", 2)
                self.answered = True
                media = re.search(r"^m=audio (\d+) RTP/AVP 0\b", answer, re.M)
                if not media or f"c=IN IP4 {IP}" not in answer:
                    raise ValueError("Expected local PCMU media")
                self.rtp.connect((IP, int(media[1])))
                self.stats.update(auth=True, setup_ms=round((time.monotonic() - begin) * 1000, 2))
            return self
        except BaseException:
            await self.__aexit__(None, None, None)
            raise

    async def __aexit__(self, *args):
        try:
            if self.answered:
                async with asyncio.timeout(2):
                    await self.send("BYE", 3)
                    code, _, _ = await self.response("3 BYE")
                    self.stats["bye_ok"] = code == 200
        except (TimeoutError, ConnectionError):
            pass
        finally:
            self.sig.close()
            self.rtp.close()

    async def exchange(self, clip, end):
        rate = 8000
        audio = read_clip(clip, rate)
        offset = 8000
        end = offset + round(end / 6)
        pcm = np.zeros((end + 12 * rate, 2), "<i2")
        pcm[offset : offset + len(audio), 0] = audio

        def finished(elapsed, last):
            return (last > end and elapsed - last > rate * 1.12) or elapsed - end > rate * 10.2

        data = await self.stream(pcm, finished)
        return dict(rate=rate, offset=offset, inputEnd=end, samples=len(data), network=self.stats), data

    async def stream(self, pcm, finished):
        """One RTP sequence and one stereo clock through the entire conversation."""
        rate = 8000
        start = time.monotonic()
        play = 0
        pacing = self.stats["pacing"] = dict(late_packets=0,max_delay_ms=0)
        clock = VoiceClock()
        profile = getattr(self.bridge,"impairment",None)
        if profile:
            seed = self.bridge.seed
            self.stats["simulation"]=sim=dict(profile=profile,seed=seed)
            clock=Receiver(pcm,sim)
            def deliver(seq,stamp,payload):
                clock.receive(seq,stamp,payload,round((time.monotonic()-start)*rate))
            up=Link(profile,seed,"up",self.rtp.send)
            down=Link(profile,seed,"down",deliver)
            sim.update(up=up.stats,down=down.stats)
        loop = asyncio.get_running_loop()

        async def receive():
            nonlocal play
            previous = None
            while True:
                packet = await loop.sock_recv(self.rtp,4096)
                item = audio_packet(packet)
                if not item:
                    continue
                seq, payload = item
                if previous is not None:
                    missing = (seq - previous - 1) % 65536
                    if missing > 32767:
                        continue
                    self.stats["missing_sequences"] += missing
                previous = seq
                n = len(payload)
                sizes = self.stats["received_sizes"]
                sizes[str(n)] = sizes.get(str(n), 0) + 1
                self.stats["down"] += 1
                if profile:
                    down.submit(seq,int.from_bytes(packet[4:8],"big"),payload)
                    continue
                play = max(play, round((time.monotonic() - start) * rate))
                if play + n > len(pcm):
                    return
                samples = audioop.ulaw2lin(payload, 2)
                pcm[play : play + n, 1] = np.frombuffer(samples, "<i2")
                play += n
                if audioop.rms(samples, 2) > 190:
                    clock.mark(play)

        rx = asyncio.create_task(receive())
        ssrc = secrets.randbits(32)
        try:
            for i in range(len(pcm) // 160):
                due=start+(i+1)*0.02
                await wait_until(due)
                delay_ms=round(1000*(time.monotonic()-due),3)
                pacing["max_delay_ms"]=max(delay_ms,pacing["max_delay_ms"])
                if delay_ms>20:
                    pacing["late_packets"]+=1
                buf = audioop.lin2ulaw(pcm[i * 160 : (i + 1) * 160, 0].tobytes(), 2)
                packet = struct.pack("!BBHII", 128, 128 if i == 0 else 0, i, i * 160, ssrc) + buf
                if profile:
                    up.submit(packet)
                    down.check()
                else:
                    await loop.sock_sendall(self.rtp, packet)
                self.stats["up"] += 1
                elapsed = round((time.monotonic() - start) * rate)
                if rx.done():
                    rx.result()
                if finished(elapsed, clock.heard(elapsed)):
                    break
        finally:
            rx.cancel()
            await asyncio.gather(rx, return_exceptions=True)
            if profile:
                up.close()
                down.close()
                up.check()
                down.check()
                play=clock.play
        return pcm[: max(play, elapsed)]


class Bridge:
    def __init__(self, lab, *, short_buffer=False, impairment=None, seed=0):
        self.impairment, self.seed = impairment,seed
        self.lab = lab
        self.binary = LOCAL / "bin" / ("sip-loopback-short" if short_buffer else "sip-loopback")
        if getattr(lab, "pcm", False):
            if not short_buffer:
                raise ValueError("The SIP PCM build requires --short-buffer")
            self.binary = LOCAL / "bin" / "sip-loopback-pcm"
        self.port = signaling_port()
        self.user = "local-test"
        self.password = secrets.token_hex(20)
        self.stack = AsyncExitStack()
        self.route = "sip"

    @property
    def route(self):
        return self._route

    @route.setter
    def route(self, v):
        self._route = v
        self.lab.caller_identity = "sip_" + CALLER if v == "sip" else "caller"

    async def __aenter__(self):
        lab = self.lab
        cfg = dict(
            api_key=lab.key,
            api_secret=lab.secret,
            ws_url=lab.url,
            redis=lab.redis,
            listen_ip=IP,
            nat_1_to_1_ip=IP,
            media_nat_1_to_1_ip=IP,
            sip_port=self.port,
            rtp_port="28200-28500",
            logging=dict(level="warn"),
        )
        try:
            with (LOCAL / "log" / "sip.log").open("ab") as log:
                process = await asyncio.create_subprocess_exec(
                    str(self.binary),
                    env={**child_env(), "SIP_CONFIG_BODY": json.dumps(cfg)},
                    stdout=log,
                    stderr=log,
                )
            self.stack.push_async_callback(terminate, process)
            await ready(process, self.port)
            self.api = api.LiveKitAPI(lab.url, lab.key, lab.secret)
            self.stack.push_async_callback(self.api.aclose)
            trunk = await self.api.sip.create_inbound_trunk(
                api.CreateSIPInboundTrunkRequest(
                    trunk=api.SIPInboundTrunkInfo(
                        name="local",
                        numbers=[EXTENSION],
                        auth_username=self.user,
                        auth_password=self.password,
                        allowed_addresses=[IP + "/32"],
                    )
                )
            )
            self.trunk_id = trunk.sip_trunk_id
            return self
        except BaseException:
            await self.stack.aclose()
            raise

    async def __aexit__(self, *args):
        await self.stack.aclose()

    async def capture(self, info, clip, end, *, interrupt=None):
        if self.route != "sip":
            return await Phone(self.route).capture(info, clip, end, interrupt=interrupt)
        if interrupt:
            raise ValueError("No interruption on this route")
        async with self.connect(info) as call:
            return await call.exchange(clip, end)

    @asynccontextmanager
    async def connect(self, info):
        rule = await self.api.sip.create_dispatch_rule(
            api.CreateSIPDispatchRuleRequest(
                dispatch_rule=api.SIPDispatchRuleInfo(
                    name="isolated",
                    trunk_ids=[self.trunk_id],
                    rule=api.SIPDispatchRule(
                        dispatch_rule_direct=api.SIPDispatchRuleDirect(room_name=info["room"])
                    ),
                )
            )
        )
        try:
            async with Call(self) as call:
                yield call
        finally:
            await self.api.sip.delete_dispatch_rule(
                api.DeleteSIPDispatchRuleRequest(sip_dispatch_rule_id=rule.sip_dispatch_rule_id)
            )


async def loopback(lab, bridge):
    root = OUT / "sip_calibration"
    root.mkdir(exist_ok=True, parents=True)
    clip = "dev-short-01"
    end = json.loads((FIXTURES / "index.json").read_text())[clip]["end"]
    room = "sip-audio-check"
    client = dict(room=room, url=lab.url, token=lab.token(room, "probe"))
    job = asyncio.create_task(bridge.capture(client, clip, end))

    async def reply():
        async with Peer(client) as peer:
            assert list(peer.room.remote_participants) == [lab.caller_identity], (
                "wrong SIP room or caller"
            )
            async for pkt in peer.stream:
                if np.max(abs(np.frombuffer(pkt.frame.data, "<i2"))) > 900:
                    break
            await asyncio.sleep(0.8)
            for i in range(32):
                audio = np.arange(i * 320, (i + 1) * 320)
                await peer.put((9500 * np.sin(2 * np.pi * 600 * audio / 16000)).astype("<i2").tobytes())
                await asyncio.sleep(0.02)
            await job

    echo = asyncio.create_task(reply())
    try:
        async with asyncio.timeout(16):
            (meta, pcm), _ = await asyncio.gather(job, echo)
        network = meta["network"]
        assert network["auth"] and network["bye_ok"] and network["down"] > 20
        regions = speech_regions(pcm[:, 1], meta["rate"])
        assert regions and np.max(abs(pcm[:, 1])) > 600, "no returned speech"
        sf.write(root / "call.wav", pcm, meta["rate"])
        save_json(root / "results.json", meta)
        print("SIP loopback passed", network)
    finally:
        echo.cancel()
        job.cancel()
        await asyncio.gather(echo, job, return_exceptions=True)


async def main(args):
    async with database() as redis:
        lab = Lab(paid=args.paid, redis=redis)
        if not args.paid:
            async with lab, Bridge(lab) as bridge:
                await loopback(lab, bridge)
            return
        choices = json.loads(args.freeze.read_text())["conditions"]
        rows = schedule(choices, args.blocks, routes=(*ROUTES, "sip"))
        await execute(
            rows, OUT / "phone", paid=True, lab=lab, caller_factory=lambda: Bridge(lab), route="sip"
        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--freeze", type=Path, default=OUT / "freeze.json")
    cli.add_argument("--paid", action="store_true")
    cli.add_argument("--blocks", type=int, choices=range(1, 6), default=5)
    asyncio.run(main(cli.parse_args()))
