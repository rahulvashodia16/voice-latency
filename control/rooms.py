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

from control.budget import Budget, check_voice_credit
from control.ports import bind_conflict, room_ports
from workers import grammar
from workers.common import (
    CLOUD_STRATEGIES,
    HYBRID_STRATEGIES,
    LARGER_MODEL,
    LOCAL_DELIVERY,
    LOCAL_MODEL,
    MAX_SECONDS,
    PREVIEW_ASR,
    RT_SECONDS,
    SETTINGS,
    instructions,
)
from workers.guidance import guide
from workers.vocabulary import VOCABULARY_STRATEGIES, vocabulary_terms

ROOT = Path(__file__).resolve().parents[1]
CONVERSATION_ADAPTER = ROOT / "bench/adapter/conversations.gguf"
LOCAL = ROOT / ".local"
KEYS = ("DEEPGRAM_API_KEY", "ELEVENLABS_API_KEY", "OPENAI_API_KEY")
WORKERS = ("livekit", "pipecat", "livekit_realtime")
IDLE_SECONDS = 120
HEARTBEAT_SECONDS = 20
FAILURES = {
    "budget": "The spending limit for this experiment was reached. This call has ended.",
    "local": "The on-device agent stopped. Run make setup-local and try again.",
    "quota": "A provider ran out of credits. Check billing before retrying.",
    "rate": "A provider is rate limiting calls. Wait a minute before retrying.",
    "auth": "A provider rejected its API key. Check the key and its permissions.",
    "provider": "A voice service stopped responding. Check the connection and try again.",
}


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


async def finish_cleanup(coro):
    """Honor cancellation after the owned process or pipe is safe to reuse."""
    task = asyncio.create_task(coro)
    cancelled = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as exc:
            cancelled = exc
    result = task.result()
    if cancelled is not None:
        raise cancelled
    return result


class Worker:
    def __init__(self, name, local=False, *, provider_keys=KEYS):
        self.name = name
        self.provider_keys = () if local else provider_keys
        self.local = local
        self.process = None
        self.events = []
        self.task = None

    async def boot(self):
        if self.process and self.process.returncode is None:
            return
        exe = ROOT / "workers" / self.name / ".venv/bin/python"
        env = child_env()
        if not self.local:
            env.update({k: os.environ[k] for k in self.provider_keys if k in os.environ})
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
        if self.task is not None:
            raise RuntimeError("Previous worker still owns the pipe")
        events = self.events = []
        ready = asyncio.Event()
        try:
            await self.send(spec)
        except BaseException:
            # The kernel can accept a start before drain returns. Never offer
            # that process to another room, even if we have no reader yet.
            await finish_cleanup(self.close())
            raise

        async def drain():
            try:
                while True:
                    event = await self.read()
                    events.append(event)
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
            failure = next((e["kind"] for e in self.events if e["event"] == "failure"), None)
            if failure:
                raise RuntimeError(
                    FAILURES["local"] if self.local else FAILURES.get(failure, FAILURES["provider"])
                )
            error = next((e.get("kind") for e in self.events if e["event"] == "error"), "startup")
            raise RuntimeError(f"{self.name} failed before ready ({error})")

    async def stop(self):
        if self.task:
            try:
                async with asyncio.timeout(4):
                    if not self.task.done():
                        await self.send({"action": "stop"})
                    await asyncio.shield(self.task)
            except (TimeoutError, RuntimeError, BrokenPipeError, ConnectionError):
                await self.close()
            self.task = None
        return self.events

    async def close(self):
        await terminate(self.process)
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        self.process = None


class Lab:
    def __init__(
        self, paid=False, redis=None, *, meter_speech=False, interactive=False, local=False, large=False,
        cloud=False, cloud_strategy="overlap", pcm=False, isolated_input=False, preview_asr=None,
        vocabulary=None,
    ):
        if cloud and (local or not paid or not interactive or meter_speech):
            raise ValueError("Cloud streaming requires a paid interactive session")
        self.cloud = cloud
        if cloud:
            from workers.tiers import DEFAULT, PROFILES

            self.answer_profile = os.getenv("VOICE_ANSWER_PROFILE", DEFAULT)
            if self.answer_profile not in PROFILES:
                raise ValueError("Unknown cloud answer profile")
        if pcm and not cloud:
            raise ValueError("PCM data requires a cloud call")
        self.pcm = pcm
        if cloud_strategy not in (CLOUD_STRATEGIES if cloud else {"overlap"}):
            raise ValueError("Invalid cloud strategy")
        if vocabulary is not None and (not cloud or cloud_strategy not in VOCABULARY_STRATEGIES):
            raise ValueError("Vocabulary requires a primary adaptive Flux stream")
        self.vocabulary = vocabulary_terms(vocabulary)
        if type(isolated_input) is not bool or isolated_input and not (cloud or local):
            raise ValueError("Isolated input requires a cloud or on-device call")
        if preview_asr is not None and (cloud_strategy not in {"assisted", "local-voice"} or preview_asr not in PREVIEW_ASR):
            raise ValueError("A private decoder requires assisted or local-voice")
        self.preview_asr = preview_asr
        self.isolated_input = isolated_input
        self.cloud_strategy = cloud_strategy
        self.experiment = {}
        if local and (paid or not interactive or meter_speech):
            raise ValueError("Local calls require a separate interactive session without providers")
        if large and not local:
            raise ValueError("The local 4B model requires on-device mode")
        self.local = local
        self.local_model = LARGER_MODEL if large else LOCAL_MODEL
        self.model = None
        self.adapter: Path | None = None
        self.delivery = LOCAL_DELIVERY if local else ""
        self.reference = False
        self.meter_speech = meter_speech
        self.interactive = interactive
        self.redis = redis
        self.caller_identity = "caller"
        self.paid = paid
        self.server = None
        providers = KEYS
        if cloud_strategy in {"openai", *HYBRID_STRATEGIES}:
            providers = ("OPENAI_API_KEY",)
        elif cloud_strategy == "local-voice":
            providers = ("DEEPGRAM_API_KEY", "OPENAI_API_KEY")
        self.provider_keys = providers
        self.workers = {k: Worker(k, local, provider_keys=providers) for k in ("livekit", "pipecat")}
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
        env = child_env()
        env["LIVEKIT_KEYS"] = f"{self.key}: {self.secret}"
        if self.redis:
            env.update(REDIS_HOST=self.redis["address"], REDIS_PASSWORD=self.redis["password"])
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=1.0)) as client:
                # No room, worker or paid provider has started yet. Retry only
                # an identified loopback collision in this child's own ports.
                for _ in range(3):
                    if await self._launch_server(exe, env, client):
                        return self
            raise RuntimeError("Media server failed. Check .local/log/server.log")
        except BaseException:
            await self.__aexit__(None, None, None)
            raise

    async def _launch_server(self, exe, env, client):
        log = LOCAL / "log" / "server.log"
        with log.open("ab") as out:
            offset = out.tell()
            ports = room_ports()
            p, tcp, udp = ports
            self.url = f"ws://127.0.0.1:{p}"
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
                str(tcp),
                "--udp-port",
                str(udp),
                env=env,
                stdout=out,
                stderr=out,
            )
        async with asyncio.timeout(10):
            while True:
                if self.server.returncode is not None:
                    await self.server.wait()
                    if bind_conflict(log, offset, ports):
                        return False
                    raise RuntimeError("Media server failed. Check .local/log/server.log")
                try:
                    async with client.get(
                        f"http://127.0.0.1:{p}/", allow_redirects=False
                    ) as response:
                        if response.status == 200 and self.server.returncode is None:
                            return True
                except (aiohttp.ClientError, TimeoutError):
                    pass
                await asyncio.sleep(0.1)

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

    @property
    def has_training_choice(self):
        return self.local and self.local_model==LOCAL_MODEL and self.adapter is None and CONVERSATION_ADAPTER.is_file()

    async def _start_model(self, prompt, *, tuned=False):
        adapter=CONVERSATION_ADAPTER if tuned else self.adapter
        # A new authenticated loopback server per call keeps the KV cache private.
        address, key = port(), secrets.token_urlsafe(32)
        base = f"http://127.0.0.1:{address}/v1"
        weights = (
            LOCAL / "models" / ("qwen-4b.gguf" if self.local_model == LARGER_MODEL else "qwen.gguf")
        )
        if not (
            weights.is_file()
            and (LOCAL / "models/phonon").is_dir()
            and (LOCAL / "models/parakeet").is_dir()
            and shutil.which("llama-server")
        ):
            raise RuntimeError(FAILURES["local"])
        self.model = await asyncio.create_subprocess_exec(
            "llama-server",
            "-m",
            str(weights),
            "--host",
            "127.0.0.1",
            "--port",
            str(address),
            "--no-webui",
            "-np",
            "1",
            "-c",
            "8192",
            "-t",
            "4",
            "-ngl",
            "99",
            "--jinja",
            "-a",
            self.local_model,
            "--reasoning",
            "off",
            "--cache-ram",
            "0",
            *(["--lora", str(adapter)] if adapter else []),
            env={**child_env(), "LLAMA_API_KEY": key},
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        async with (
            asyncio.timeout(30),
            aiohttp.ClientSession(headers={"Authorization": f"Bearer {key}"}) as http,
        ):
            while self.model.returncode is None:
                try:
                    async with http.get(base + "/models") as response:
                        if response.status == 200:
                            break
                except aiohttp.ClientConnectionError:
                    pass
                await asyncio.sleep(0.1)
            else:
                raise RuntimeError(FAILURES["local"])
            # Prefill just the system instructions. Discard the one warmup token.
            async with http.post(
                base + "/chat/completions",
                json=dict(
                    model=self.local_model,
                    max_tokens=1,
                    messages=[dict(role="system", content=prompt), dict(role="user", content="")],
                ),
            ) as response:
                if response.status != 200:
                    raise RuntimeError(FAILURES["local"])
                await response.read()
        return dict(base_url=base, api_key=key)

    async def start(self, worker, condition="A", history="", eagerness="medium", notes="", training=""):
        if training and (training!="conversation" or not self.has_training_choice):
            raise ValueError("Conversation training is only available for the local 2B model.")
        if worker not in WORKERS or condition not in (*SETTINGS, "D"):
            raise ValueError("unknown experiment")
        live = condition == "live"
        realtime = worker == "livekit_realtime"
        if self.cloud and (not live or realtime):
            raise ValueError("Cloud streaming requires LiveKit or Pipecat in live mode")
        if live and (not self.interactive or history):
            raise ValueError("Live mode requires an interactive session without preset history.")
        levels = {"low", "medium", "high"}
        if self.local:
            levels.update(("adaptive", "balanced"))
            if grammar.available():
                levels.update(("direct", "direct-guarded"))
        if (not live and realtime != (condition == "D")) or eagerness not in levels:
            raise ValueError("incompatible experiment")
        if worker == "pipecat" and condition == "E":
            raise ValueError("E is a LiveKit-only synthesis test")
        if len(history) > 140:
            raise ValueError("context too long")
        if self.local and (not live or realtime):
            raise ValueError("The on-device server accepts only LiveKit or Pipecat microphone calls.")
        if not self.paid and not self.local:
            raise PermissionError("Paid sessions are disabled. Use --paid to opt in.")
        needed = ("OPENAI_API_KEY",) if realtime else self.provider_keys
        if self.paid and any(not os.getenv(k) for k in needed):
            raise RuntimeError("Missing provider configuration")
        async with self.lock:
            if self.active:
                raise RuntimeError("Another session is active")
            room = "lab-" + secrets.token_hex(12)
            w = self.workers["livekit" if realtime else worker]
            self.active_info = {}
            warning = (
                await check_voice_credit() if self.paid and self.interactive and "ELEVENLABS_API_KEY" in needed else ""
            )
            try:
                await w.boot()
            except (OSError, RuntimeError) as exc:
                if self.local:
                    raise RuntimeError(FAILURES["local"]) from exc
                raise
            metered = self.meter_speech and not self.interactive and not realtime
            reservation = (
                None if self.interactive else self.budget.reserve(room, "metered" if metered else worker)
            )
            self.active = w
            self.active_info = dict(
                session_id=room,
                worker=worker,
                condition=condition,
                reserved_cents=reservation,
                started=time.time(),
            )
            try:
                prompt = ""
                if self.local:
                    prompt = guide(notes) if self.reference else instructions("local", notes) + self.delivery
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
                        interactive=self.interactive,
                        cloud=self.cloud,
                        **({"answer_profile": self.answer_profile} if self.cloud else {}),
                        pcm=self.pcm,
                        isolated_input=self.isolated_input,
                        preview_asr=self.preview_asr,
                        **({"vocabulary": self.vocabulary} if self.vocabulary is not None else {}),
                        cloud_strategy=self.cloud_strategy,
                        experiment=self.experiment,
                        notes=notes,
                        **(
                            {
                                "local": await self._start_model(prompt,tuned=True) if training else await self._start_model(prompt),
                                "local_prompt": prompt,
                                "local_model": self.local_model,
                            }
                            if self.local
                            else {}
                        ),
                    )
                )
                self.active_info["ready_ms"] = round((time.time() - self.active_info["started"]) * 1000)
                remaining = (
                    None
                    if live
                    else (RT_SECONDS if realtime else MAX_SECONDS) - self.active_info["ready_ms"] / 1000
                )
                if self.interactive:
                    self.active_info.update(heartbeat=time.monotonic(), activity=time.monotonic())
                self.watchdog = asyncio.create_task(self._watch(room, w, remaining))
                return dict(
                    room=room,
                    url=self.url,
                    token=self.token(room, "caller"),
                    seconds=None if live else int(remaining),
                    warning=warning,
                )
            except BaseException as exc:
                self.active_info["reason"] = "Failed to start"
                await self._finish(w)
                if self.local and isinstance(exc, (RuntimeError, OSError, aiohttp.ClientError)):
                    raise RuntimeError(FAILURES["local"]) from exc
                raise

    async def _watch(self, room, worker, remaining):
        if not self.interactive:
            await asyncio.sleep(max(0.1, remaining))
            await self.stop(room)
            return
        info = self.active_info
        cursor = 0
        deadline = time.monotonic() + remaining if remaining is not None else None
        while self.active is worker and self.active_info is info:
            now = time.monotonic()
            for event in worker.events[cursor:]:
                name = event["event"]
                if name == "failure":
                    info["reason"] = (
                        FAILURES["local"]
                        if self.local
                        else FAILURES.get(event["kind"], FAILURES["provider"])
                    )
                    break
                if name == "provider_end":
                    info["waiting"] = now
                elif name in {"speech_start", "voiced_pcm"}:
                    info.pop("waiting", None)
                elif name == "state":
                    info["speaking"] = event.get("state") == "speaking"
                    if info["speaking"]:
                        info.pop("waiting", None)
                if name in {
                    "speech_start",
                    "interim",
                    "final",
                    "answer",
                    "voiced_pcm",
                    "speech_sent",
                    "provider_end",
                    "state",
                }:
                    info["activity"] = now
            cursor = len(worker.events)
            if "reason" in info:
                break
            if deadline is not None and now >= deadline:
                info["reason"] = "The recorded trial reached its time limit."
            elif worker.task and worker.task.done():
                info["reason"] = "The agent disconnected. Start a new call to reconnect."
            elif now - info["heartbeat"] >= HEARTBEAT_SECONDS:
                info["reason"] = "The browser stopped responding. The call has ended."
            elif not info.get("speaking") and now - info["activity"] >= IDLE_SECONDS:
                info["reason"] = "Call ended after two minutes without speech."
            else:
                await asyncio.sleep(0.25)
                continue
            break
        await self.stop(room)

    async def change_pause(self, room, level):
        """Wait for the audio worker to acknowledge this room's exact request."""
        if level not in ("low", "medium", "high") and not (self.local and level == "adaptive"):
            raise ValueError("Unsupported eagerness setting.")
        async with self.lock:
            worker, info = self.active, self.active_info
            if (not (self.local or self.cloud) or not worker or info.get("session_id") != room
                    or info.get("clip") != "mic" or "reason" in info):
                raise LookupError("Call is no longer active.")
            rid = secrets.token_hex(12)
            cursor = len(worker.events)
            async with asyncio.timeout(2.5):
                await worker.send(dict(action="pause", room=room, level=level, request_id=rid))
                while True:
                    for event in worker.events[cursor:]:
                        if (event["event"] == "pause_applied" and event.get("request_id") == rid
                                and event.get("level") == level):
                            return dict(level=level, pause_ms=event["pause_ms"])
                    cursor = len(worker.events)
                    if not worker.task or worker.task.done():
                        raise LookupError("Call is no longer active.")
                    await asyncio.sleep(0.015)

    async def stop(self, room=None):
        async with self.lock:
            if not self.active or (room and room != self.active_info["session_id"]):
                return []
            if self.watchdog and self.watchdog != asyncio.current_task():
                self.watchdog.cancel()
            self.watchdog = None
            return await self._finish(self.active)

    async def _finish(self, worker):
        # Both the session marker and lock must outlive a cancelled HTTP
        # request. A stale drain must never consume another room's stdout.
        try:
            return await finish_cleanup(self._retire(worker))
        finally:
            self.active = None

    async def _retire(self, worker):
        try:
            events = await worker.stop()
        except BaseException:
            await worker.close()
            raise
        finally:
            await terminate(self.model)
            self.model = None
        if self.interactive:
            worker.events = []
            if self.paid:
                self._record_usage(events)
        return events

    def _record_usage(self, events):
        # The study's preauthorizations stay frozen. Log observed units without caller text.
        info = self.active_info
        record = dict(
            started=info["started"],
            seconds=round(time.time() - info["started"], 2),
            worker=info["worker"],
            condition=info["condition"],
            requests=sum(e["event"] == "llm_request" for e in events),
            strategy=self.cloud_strategy if self.cloud else None,
            draft_requests=sum(e["event"] == "draft_request" for e in events),
            synthesis_requests=sum(e["event"] == "synthesis_input" for e in events),
            synthesis_chars=sum(len(e["text"]) for e in events if e["event"] == "synthesis_input"),
            speech_chars=sum(e["chars"] for e in events if e["event"] == "speech_sent"),
            input_tokens=sum(e.get("input_tokens") or 0 for e in events if e["event"] == "usage"),
            output_tokens=sum(e.get("output_tokens") or 0 for e in events if e["event"] == "usage"),
            reason=info.get("reason", "stopped"),
        )
        with (LOCAL / "interactive.jsonl").open("a") as file:
            print(json.dumps(record), file=file)
