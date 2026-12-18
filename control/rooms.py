"""Isolated rooms on a loopback LiveKit server. Each session has exactly one worker."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import shutil
import socket
import time
from datetime import timedelta
from pathlib import Path

import aiohttp
from livekit import api

from control.budget import Budget
from workers.common import MAX_SECONDS, RT_SECONDS, SETTINGS

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"
KEYS = ("DEEPGRAM_API_KEY", "ELEVENLABS_API_KEY", "OPENAI_API_KEY")
WORKERS = ("livekit", "pipecat", "livekit_realtime")


def child_env():
    return {
        k: v
        for k, v in os.environ.items()
        if k
        in ("PATH", "HOME", "TMPDIR", "TMP", "TEMP", "LANG", "LC_ALL", "SSL_CERT_FILE", "SYSTEMROOT")
    }


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def terminate(p):
    if p and p.returncode is None:
        try:
            p.terminate()
            await asyncio.wait_for(p.wait(), 3)
        except (TimeoutError, ProcessLookupError):
            if p.returncode is None:
                p.kill()
            await p.wait()


class Worker:
    def __init__(self, name):
        self.name = name
        self.process = None
        self.events = []
        self.task = None

    async def boot(self):
        if self.process and self.process.returncode is None:
            return
        exe = ROOT / "workers" / self.name / ".venv/bin/python"
        env = child_env()
        env.update({k: os.environ[k] for k in KEYS if k in os.environ})
        env.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", PYTHONUNBUFFERED="1")
        with (LOCAL / "log" / (self.name + ".log")).open("ab") as out:
            self.process = await asyncio.create_subprocess_exec(
                str(exe),
                "-m",
                f"workers.{self.name}.agent",
                cwd=ROOT,
                env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=out,
            )
        try:
            async with asyncio.timeout(45):
                if (await self.read()).get("event") != "boot":
                    raise RuntimeError("worker failed to initialize")
        except BaseException:
            await self.close()
            raise

    async def read(self):
        while line := await self.process.stdout.readline():
            try:
                event = json.loads(line)
                if isinstance(event, dict) and "clock_id" in event:
                    return event
            except (ValueError, UnicodeDecodeError):
                continue
        raise RuntimeError(f"{self.name} worker exited. Check its private diagnostic log.")

    async def send(self, spec):
        self.process.stdin.write(json.dumps(spec).encode() + b"\n")
        await self.process.stdin.drain()

    async def start(self, spec):
        self.events = []
        ready = asyncio.Event()
        await self.send(spec)

        async def drain():
            try:
                while True:
                    event = await self.read()
                    self.events.append(event)
                    if event["event"] == "ready":
                        ready.set()
                    if event["event"] == "done":
                        return
            finally:
                ready.set()

        self.task = asyncio.create_task(drain())
        await asyncio.wait_for(ready.wait(), 20)
        if self.task.done():
            await self.task
            error = next((e.get("kind") for e in self.events if e["event"] == "error"), "startup")
            raise RuntimeError(f"{self.name} failed before ready ({error})")

    async def stop(self):
        if self.task:
            try:
                if not self.task.done():
                    await self.send({"action": "stop"})
                await asyncio.wait_for(asyncio.shield(self.task), 4)
            except (TimeoutError, RuntimeError, BrokenPipeError, ConnectionError):
                await self.close()
            self.task = None
        return self.events

    async def close(self):
        await terminate(self.process)
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)
        self.process = None


class Lab:
    def __init__(self, paid=False, redis=None, *, meter_speech=False):
        self.meter_speech = meter_speech
        self.redis = redis
        self.caller_identity = "caller"
        self.paid = paid
        self.server = None
        self.workers = {k: Worker(k) for k in ("livekit", "pipecat")}
        self.key = "bench" + secrets.token_hex(6)
        self.secret = secrets.token_urlsafe(36)
        self.active = None
        self.watchdog = None
        self.lock = asyncio.Lock()
        self.active_info = {}
        self.budget = Budget(LOCAL / "spending.sqlite")

    async def __aenter__(self):
        (LOCAL / "log").mkdir(parents=True, exist_ok=True)
        os.chmod(LOCAL, 0o700)
        exe = (
            os.environ.get("LIVEKIT_SERVER")
            or shutil.which("livekit-server")
            or str(LOCAL / "bin/livekit-server")
        )
        version = await asyncio.create_subprocess_exec(
            exe, "--version", stdout=asyncio.subprocess.PIPE, env=child_env()
        )
        self.server_version = (await version.communicate())[0].decode().strip()
        p = port()
        self.url = f"ws://127.0.0.1:{p}"
        env = child_env()
        env["LIVEKIT_KEYS"] = f"{self.key}: {self.secret}"
        if self.redis:
            env.update(REDIS_HOST=self.redis["address"], REDIS_PASSWORD=self.redis["password"])
        with (LOCAL / "log" / "server.log").open("ab") as out:
            self.server = await asyncio.create_subprocess_exec(
                exe,
                "--bind",
                "127.0.0.1",
                "--node-ip",
                "127.0.0.1",
                "--rtc.enable_loopback_candidate",
                "--port",
                str(p),
                "--rtc.tcp_port",
                str(port()),
                "--udp-port",
                str(port()),
                env=env,
                stdout=out,
                stderr=out,
            )
        try:
            async with aiohttp.ClientSession() as client:
                for _ in range(100):
                    if self.server.returncode is not None:
                        raise RuntimeError("Media server failed. Check .local/log/server.log")
                    try:
                        async with client.get(f"http://127.0.0.1:{p}/") as response:
                            if response.status == 200:
                                return self
                    except aiohttp.ClientError:
                        pass
                    await asyncio.sleep(0.1)
            raise TimeoutError("LiveKit readiness")
        except BaseException:
            await self.__aexit__(None, None, None)
            raise

    async def __aexit__(self, *exc):
        try:
            await self.stop()
        finally:
            await asyncio.gather(*(w.close() for w in self.workers.values()))
            await terminate(self.server)
            self.budget.close()

    def token(self, room, identity):
        return (
            api.AccessToken(self.key, self.secret)
            .with_identity(identity)
            .with_ttl(timedelta(minutes=2))
            .with_grants(
                api.VideoGrants(
                    room_join=True,
                    room=room,
                    can_publish=True,
                    can_subscribe=True,
                    can_publish_data=True,
                )
            )
            .to_jwt()
        )

    async def start(self, worker, condition="A", history="", eagerness="medium"):
        if worker not in WORKERS or condition not in (*SETTINGS, "D"):
            raise ValueError("unknown experiment")
        if (worker == "livekit_realtime") != (condition == "D") or eagerness not in {
            "low",
            "medium",
            "high",
        }:
            raise ValueError("incompatible experiment")
        if worker == "pipecat" and condition == "E":
            raise ValueError("E is a LiveKit-only synthesis test")
        if len(history) > 140:
            raise ValueError("context too long")
        if not self.paid:
            raise PermissionError("Paid sessions are disabled. Use --paid to opt in.")
        needed = KEYS if condition != "D" else ("OPENAI_API_KEY",)
        if any(not os.getenv(k) for k in needed):
            raise RuntimeError("Missing provider configuration")
        async with self.lock:
            if self.active:
                raise RuntimeError("Another session is active")
            room = "lab-" + secrets.token_hex(12)
            w = self.workers["livekit" if condition == "D" else worker]
            self.active_info = {}
            await w.boot()
            metered = self.meter_speech and condition != "D"
            reservation = self.budget.reserve(room, "metered" if metered else worker)
            self.active = w
            self.active_info = dict(
                session_id=room,
                worker=worker,
                condition=condition,
                reserved_cents=reservation,
                started=time.time(),
            )
            try:
                await w.start(
                    dict(
                        action="start",
                        worker=worker,
                        url=self.url,
                        condition=condition,
                        room=room,
                        token=self.token(room, "agent-" + worker),
                        history=history,
                        caller_identity=self.caller_identity,
                        eagerness=eagerness,
                        meter_speech=metered,
                    )
                )
                self.active_info["ready_ms"] = round((time.time() - self.active_info["started"]) * 1000)
                remaining = (RT_SECONDS if condition == "D" else MAX_SECONDS) - self.active_info[
                    "ready_ms"
                ] / 1000

                async def expire():
                    await asyncio.sleep(max(0.1, remaining))
                    await self.stop(room)

                self.watchdog = asyncio.create_task(expire())
                return dict(
                    room=room, url=self.url, token=self.token(room, "caller"), seconds=int(remaining)
                )
            except BaseException:
                await w.stop()
                self.active = None
                raise

    async def stop(self, room=None):
        async with self.lock:
            if not self.active or (room and room != self.active_info["session_id"]):
                return []
            if self.watchdog and self.watchdog != asyncio.current_task():
                self.watchdog.cancel()
            self.watchdog = None
            w = self.active
            self.active = None
            return await w.stop()
