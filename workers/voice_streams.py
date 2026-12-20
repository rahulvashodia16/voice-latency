"""One reader per provider WebSocket, bounded lanes and cancellation-safe receipts."""

import asyncio
import sqlite3
from collections import deque
from dataclasses import dataclass

import aiohttp

from control.admission import Pressure, optional_work

_CLOSED = object()
_TERMINAL = {
    "response.completed",
    "response.failed",
    "response.incomplete",
    "response.cancelled",
    "error",
}


class ProviderFault(RuntimeError):
    def __init__(self, reason, *, retryable=False):
        self.retryable = retryable
        super().__init__(reason)

    @classmethod
    def category(cls, event):
        raw = event.get("error") or (event.get("response") or {}).get("error") or event
        code = str(raw).casefold()
        if any(k in code for k in ("quota", "credit", "billing", "insufficient", "402")):
            return cls("provider quota")
        if any(k in code for k in ("429", "rate_limit", "rate limit", "concurrent")):
            return cls("provider rate limit")
        if any(k in code for k in ("api_key", "auth", "401", "403")):
            return cls("provider authentication")
        if any(k in code for k in ("server_error", "unavailable", "overload", "503")):
            return cls("provider unavailable", retryable=True)
        return cls("provider rejected stream")


def response_identity(event):
    """Read only response-level identifiers. Stream names may be reused."""
    uid = event.get("response_id")
    response = event.get("response")
    nested = response.get("id") if isinstance(response, dict) else None
    if uid is None:
        uid = nested
    if uid is not None and (
        not isinstance(uid, str) or not uid or (nested is not None and uid != nested)
    ):
        raise ProviderFault("invalid response identity")
    return uid


class NotAdmitted(ProviderFault):
    """A private local refusal occurred before reserving or submitting anything."""

    def __init__(self):
        super().__init__("provider capacity")


@dataclass
class Lane:
    inbox: asyncio.Queue
    receipt: object
    timer: asyncio.TimerHandle | None = None
    abandoned: bool = False
    permit: object = None
    terminal: object = None
    owner: asyncio.Task | None = None
    submitted: float | None = None
    has_audio: bool = False
    overdue: bool = False
    response_id: str | None = None
    disputed: bool = False

    def push(self, event):
        if self.abandoned:
            return
        try:
            self.inbox.put_nowait(event)
        except asyncio.QueueFull:
            # Fail this stream, never truncate audio or block the other lanes.
            while not self.inbox.empty():
                self.inbox.get_nowait()
            self.inbox.put_nowait(ProviderFault("provider backpressure"))
            self.abandoned = True

    def finish(self, event=None, error=None):
        self.timer.cancel()
        if self.permit:
            self.permit.finish(certain=event is not None)
        if self.receipt and event is not None:
            try:
                self.receipt(event)
            except Exception:
                error = ProviderFault("usage settlement failed")
                if self.permit:
                    self.permit.pool.trace.log(
                        "settlement_failed", provider=self.permit.provider, permit=self.permit.row
                    )
        # Keep one terminal result outside the bounded data queue. A valid
        # burst at capacity must not be discarded to make room for EOF.
        if not self.abandoned:
            self.terminal = error if error is not None else event
            if self.terminal is None:
                self.terminal = _CLOSED
            if self.inbox.empty():
                self.inbox.put_nowait(_CLOSED)


class Channel:
    """Multiplex private drafts. Canceled lanes drain and settle until terminal."""

    # Match the existing one-second patience for response classification.
    idle_limit = 1.0

    def __init__(self, session, provider, url, headers, params=None, *, queue_size=128, expiry=12.0):
        if provider not in {"openai", "elevenlabs"} or queue_size < 1 or expiry <= 0:
            raise ValueError("Invalid streaming channel")
        self.session, self.provider, self.url = session, provider, url
        self.headers, self.params = headers, params
        self.capacity = 12 if provider == "openai" else 5
        self.pending = {}
        self.queue_size, self.expiry = queue_size, expiry
        self.ws = self.reader = None
        self.draining = False
        self.closed = False
        self.seq = 0
        self.retiring = set()
        self.lock = asyncio.Lock()
        self.admission = None
        self.activity = self.last_received = 0.0

    async def __aenter__(self):
        await self.connect()
        return self

    async def __aexit__(self, *args):
        await self.close()

    async def _open(self):
        if self.closed:
            raise ProviderFault("channel closed")
        if (
            self.ws
            and not self.ws.closed
            and not self.draining
            and self.reader
            and not self.reader.done()
            and not self.reader.cancelling()
        ):
            return
        await self._finish_reader()
        try:
            self.ws = await self.session.ws_connect(
                self.url, headers=self.headers, params=self.params, heartbeat=20, max_msg_size=2**20
            )
        except aiohttp.WSServerHandshakeError as exc:
            raise ProviderFault.category(dict(status=exc.status)) from None
        except (aiohttp.ClientError, OSError) as exc:
            raise ProviderFault("connection failed", retryable=True) from exc
        self.draining = False
        self.reader = asyncio.create_task(self._receive(self.ws))

    async def _close_socket(self, ws):
        # The reader owns shutdown. A peer that never acknowledges close
        # must not prevent the next request from opening a fresh socket.
        try:
            async with asyncio.timeout(0.35):
                await ws.close()
        except (TimeoutError, aiohttp.ClientError, OSError):
            pass

    async def _finish_reader(self):
        if self.reader:
            if not self.draining and not self.reader.cancelling():
                self.reader.cancel()
            await asyncio.gather(self.reader, return_exceptions=True)
        if self.ws and not self.draining:
            # Cancellation before the reader's first scheduling turn skips
            # its finally block. Only in that case do we own the close.
            self.draining = True
            await self._close_socket(self.ws)

    async def connect(self):
        async with self.lock:
            await self._open()

    def retire(self, task):
        """Track losing transport cleanup without stalling a complete winner."""
        self.retiring.add(task)
        task.add_done_callback(self.retiring.discard)

    def _drop(self, error):
        lanes, self.pending = self.pending, {}
        for lane in lanes.values():
            lane.finish(error=ProviderFault("speech interrupted") if lane.has_audio else error)

    def retire_idle(self, owner):
        """Retire an unresponsive text connection only for its sole live owner.

        Canceled consumers still own reservations, and may still produce
        messages. Any traffic on the connection is evidence of progress.
        """
        if (
            self.provider != "openai" or self.lock.locked() or self.closed
            or not self.reader or self.reader.done() or self.reader.cancelling()
            or not owner or owner.done() or owner.cancelling()
            or asyncio.get_running_loop().time() - self.activity < self.idle_limit
        ):
            return False
        active = [lane for lane in self.pending.values() if not lane.abandoned]
        if len(active) != 1 or active[0].owner is not owner or not active[0].inbox.empty():
            return False
        self._drop(ProviderFault("idle answer connection", retryable=True))
        self.reader.cancel()
        return True

    def _check_orphans(self):
        # The last live answer finished or was canceled. Start cooldown on
        # the overdue text stream now, without waiting another full deadline.
        if self.provider == "openai" and all(lane.abandoned for lane in self.pending.values()):
            for label, lane in self.pending.items():
                if lane.overdue:
                    # Recheck ownership and siblings outside the reader.
                    lane.timer.cancel()
                    lane.timer = asyncio.get_running_loop().call_later(0, self._expire, label, lane)
                    break

    def _expire(self, label, lane):
        if self.pending.get(label) is lane:
            if lane.abandoned:
                # A discarded draft or opening still occupies a provider stream.
                # Keep its slot until terminal or retirement. A live sibling
                # gets its own deadline before we retire this shared socket.
                deadlines = [
                    other.timer.when() for other in self.pending.values()
                    if other is not lane and not other.abandoned and other.timer
                ]
                if deadlines:
                    try:
                        if lane.permit:
                            lane.permit.pool.renew(lane.permit)
                    except sqlite3.Error:
                        # An expired stream cannot occupy this socket without
                        # a renewed permit. A ledger failure cannot authorize
                        # a retry, and must not escape the timer callback.
                        self._drop(ProviderFault("stream lease renewal failed"))
                        self.reader.cancel()
                        return
                    except Pressure:
                        pass
                    else:
                        loop = asyncio.get_running_loop()
                        lane.overdue = True
                        lane.timer.cancel()
                        lane.timer = loop.call_at(
                            max(loop.time() + 0.01, min(deadlines)), self._expire, label, lane
                        )
                        return
            # A provider that never sends a terminal cannot authorize label reuse.
            # Retire the whole broken connection, including any abandoned lanes.
            self._drop(ProviderFault("provider timeout", retryable=True))
            self.reader.cancel()

    def _owns(self, lane, event, recent):
        # A canceled consumer can no longer check its own receipt. Check
        # ownership in the reader, before reconciling any reservation.
        try:
            uid = response_identity(event)
        except ProviderFault:
            return False
        if uid is None:
            return not lane.disputed
        if lane.response_id is not None:
            return uid == lane.response_id
        if lane.disputed or uid in recent or any(other.response_id == uid for other in self.pending.values()):
            return False
        lane.response_id = uid
        return True

    async def _receive(self, ws):
        # Keep the previous two rotations on this connection. Stream names
        # are finite and a delayed duplicate can precede a new response.
        recent = deque(maxlen=2 * self.capacity)
        problem = ProviderFault("provider disconnected", retryable=True)
        try:
            async for message in ws:
                self.last_received = self.activity = asyncio.get_running_loop().time()
                event = message.json()
                if self.provider == "openai":
                    label = event.get("stream_id")
                    terminal = event["type"] in _TERMINAL
                    failure = event.get("error") or event.get("type") in {"error", "response.failed"}
                    lane = self.pending.get(label)
                    if lane and not self._owns(lane, event, recent):
                        if not lane.disputed:
                            lane.disputed = True
                            lane.push(ProviderFault("ambiguous response identity"))
                        # Keep the slot until a known owner's terminal or
                        # timeout. Never infer a charge from a foreign ID.
                        continue
                    if lane and (terminal or failure) and lane.response_id is not None:
                        recent.append(lane.response_id)
                    if lane and event["type"] == "response.completed":
                        response = event.get("response", {})
                        if (not isinstance(response, dict)
                                or response.get("status", "completed") != "completed"
                                or response.get("error") is not None
                                or response.get("incomplete_details") is not None):
                            # A contradictory terminal cannot certify usage
                            # or promote a queued sentence to a full answer.
                            del self.pending[label]
                            lane.finish(error=ProviderFault("unconfirmed completion"))
                            self._check_orphans()
                            continue
                else:
                    labels = [event[k] for k in ("contextId", "context_id") if k in event]
                    audio = event.get("audio")
                    if (any(not isinstance(x, str) or not x for x in labels)
                            or len(set(labels)) > 1 or (not labels and audio not in (None, ""))):
                        problem = ProviderFault("invalid speech context")
                        break
                    label = labels[0] if labels else None
                    lane = self.pending.get(label)
                    failure = event.get("error") is not None or event.get("type") == "error"
                    # Flash sends null on ordinary PCM packets. It holds
                    # the lane open. Only an explicit true can complete it.
                    flags = [event[k] for k in ("isFinal", "is_final") if k in event]
                    if not lane and label is not None:
                        # Only a previously issued, retired context can safely
                        # receive late audio. Other labels cannot identify it.
                        if audio not in (None, "") and not (
                            label.isascii() and label.isdigit() and len(label) <= len(str(self.seq))
                            and not label.startswith("0") and int(label) <= self.seq
                        ):
                            problem = ProviderFault("unknown speech context")
                            break
                        continue
                    if not lane and any(flags):
                        problem = ProviderFault("missing speech context")
                        break
                    if lane and audio not in (None, ""):
                        lane.has_audio = True
                    if lane and (
                        (audio is not None and not isinstance(audio, str))
                        or any(v is not None and type(v) is not bool for v in flags)
                        or (flags and any(flags) != all(flags))
                    ):
                        # Retain the permit until its real terminal or timeout.
                        lane.push(ProviderFault("invalid speech packet"))
                        continue
                    terminal = any(flags)
                if not lane:
                    if label is None and failure:
                        problem = ProviderFault.category(event)
                        break
                    continue
                if terminal or failure:
                    del self.pending[label]
                    # A consumer may return at the first completion. Reconcile
                    # before exposing it, even if the consumer was abandoned.
                    error = ProviderFault.category(event) if failure else None
                    if error and lane.has_audio:
                        error = ProviderFault("speech interrupted")
                    lane.finish(event, error)
                    self._check_orphans()
                else:
                    lane.push(event)
        except (aiohttp.ClientError, OSError, ValueError, TypeError, KeyError, AttributeError):
            pass
        finally:
            # Stop admission before waking any failed consumer. The socket
            # may still claim to be open while the handshake is in progress.
            self.draining = True
            self._drop(problem)
            await self._close_socket(ws)

    def _messages(self, body):
        if len(self.pending) >= self.capacity:
            if optional_work.get():
                raise NotAdmitted()
            raise ProviderFault("provider capacity")
        if self.provider == "openai":
            # Rotate within the documented limit on named streams. Skip every
            # unresolved request, even one whose consumer was canceled.
            while True:
                self.seq = (self.seq + 1) % self.capacity
                label = f"s{self.seq}"
                if label not in self.pending:
                    return label, [dict(type="response.create", stream_id=label, **body)]
        self.seq += 1
        label = str(self.seq)
        return label, [
            dict(context_id=label, **fields)
            for fields in (
                {"text": " "},
                {"text": body + " "},
                {"flush": True},
                {"close_context": True},
            )
        ]

    async def request(self, body, *, receipt=None, before_send=None, submitted=None):
        async with self.lock:
            await self._open()
            label, messages = self._messages(body)
            try:
                permit = (
                    self.admission.request(self.provider, optional=optional_work.get())
                    if self.admission is not None
                    else None
                )
            except Pressure as exc:
                if optional_work.get():
                    raise NotAdmitted() from exc
                raise ProviderFault("provider capacity") from exc
            if before_send:
                try:
                    receipt = before_send()
                except BaseException:
                    if permit:
                        permit.finish(certain=True)
                    raise
            lane = self.pending[label] = Lane(
                asyncio.Queue(self.queue_size), receipt, permit=permit, owner=asyncio.current_task()
            )
            lane.timer = asyncio.get_running_loop().call_later(self.expiry, self._expire, label, lane)
            try:
                # The reader's deadline can retire a failed connection but
                # cannot itself release a blocked writer holding this lock.
                async with asyncio.timeout_at(lane.timer.when()):
                    for message in messages:
                        # An error can arrive during any multi-context write.
                        # Don't send more text after a refusal. A successful
                        # flush still needs its explicit close_context.
                        if isinstance(lane.terminal, Exception):
                            break
                        await self.ws.send_json(message)
                    else:
                        lane.submitted = self.activity = asyncio.get_running_loop().time()
                        if submitted is not None:
                            submitted.set()
                        if permit:
                            permit.pool.trace.log(
                                "provider_sent",
                                provider=permit.provider,
                                permit=permit.row,
                                optional=optional_work.get(),
                            )
            except BaseException as exc:
                self._drop(ProviderFault("provider write interrupted", retryable=True))
                await self._finish_reader()
                if isinstance(exc, (aiohttp.ClientError, OSError, ConnectionError)):
                    raise ProviderFault("provider send failed", retryable=not lane.has_audio) from exc
                raise
        try:
            while lane.terminal is None or not lane.inbox.empty():
                item = await lane.inbox.get()
                if item is _CLOSED:
                    break
                if isinstance(item, Exception):
                    raise item
                yield item
            if isinstance(lane.terminal, Exception):
                raise lane.terminal
            if lane.terminal is not _CLOSED:
                yield lane.terminal
        finally:
            lane.abandoned = True
            self._check_orphans()

    async def close(self):
        async with self.lock:
            self.closed = True
            self._drop(ProviderFault("channel closed"))
            await self._finish_reader()
        if self.retiring:
            await asyncio.gather(*tuple(self.retiring), return_exceptions=True)
