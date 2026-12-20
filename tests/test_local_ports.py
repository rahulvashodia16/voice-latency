"""A TCP availability check cannot identify a free UDP socket."""

import errno
import os
import socket
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from control import ports, rooms

LOCAL = "127.0.0.1"


def test_tcp_check_cannot_establish_udp_availability():
    with socket.socket(type=socket.SOCK_DGRAM) as owner:
        owner.bind((LOCAL, 0))
        chosen = owner.getsockname()
        with socket.socket() as tcp:
            tcp.bind(chosen)
        with socket.socket(type=socket.SOCK_DGRAM) as second:
            with pytest.raises(OSError) as error:
                second.bind(chosen)
            assert error.value.errno == errno.EADDRINUSE


def test_room_ports_probed_with_requested_transports_then_released(monkeypatch):
    seen = []
    factory = socket.socket

    def make(*args, **kwargs):
        value = factory(*args, **kwargs)
        seen.append(value)
        return value

    with monkeypatch.context() as context:
        context.setattr(ports.socket, "socket", make)
        http, tcp, udp = ports.room_ports()
    assert http != tcp
    assert [s.type for s in seen] == [socket.SOCK_STREAM, socket.SOCK_STREAM, socket.SOCK_DGRAM]
    assert all(s.fileno() == -1 for s in seen)
    with (
        socket.socket() as web,
        socket.socket() as media,
        socket.socket(type=socket.SOCK_DGRAM) as packets,
    ):
        for device, number in ((web, http), (media, tcp), (packets, udp)):
            device.bind((LOCAL, number))


def test_signaling_needs_both_transports():
    p = ports.signaling_port()
    with socket.socket() as tcp, socket.socket(type=socket.SOCK_DGRAM) as udp:
        tcp.bind((LOCAL, p))
        udp.bind((LOCAL, p))


@pytest.mark.parametrize("err,attempts", [(errno.EADDRINUSE, 8), (errno.EACCES, 1)])
def test_signaling_collision_retry_only_for_busy_port(monkeypatch, err, attempts):
    calls = []
    factory = socket.socket

    class Busy(factory):
        def bind(self, address):
            if self.type == socket.SOCK_DGRAM:
                calls.append(self)
                raise OSError(err, "test")
            return super().bind(address)

    monkeypatch.setattr(ports.socket, "socket", Busy)
    with pytest.raises(OSError) as error:
        ports.signaling_port()
    assert len(calls) == attempts and error.value.errno == err
    assert all(s.fileno() == -1 for s in calls)


def test_conflict_requires_current_ports_current_attempt_and_exact_transport(tmp_path):
    file = tmp_path / "media.log"
    udp = b"listen udp 127.0.0.1:51002: bind: address already in use\n"
    file.write_bytes(udp)
    numbers = (51000, 51001, 51002)
    assert ports.bind_conflict(file, 0, numbers)
    assert not ports.bind_conflict(file, len(udp), numbers)
    for extra in (
        b"invalid configuration",
        udp.replace(b"udp", b"tcp"),
        udp.replace(b"51002", b"51003"),
    ):
        file.write_bytes(udp + extra)
        assert not ports.bind_conflict(file, len(udp), numbers)
    file.write_bytes(udp + b"listen tcp 127.0.0.1:51001: bind: address already in use\n")
    assert ports.bind_conflict(file, len(udp), numbers)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message,expected",
    [
        ("listen udp 127.0.0.1:{port}: bind: address already in use", 3),
        ("invalid node configuration", 1),
        ("listen udp 127.0.0.1:1: bind: address already in use", 1),
    ],
)
async def test_server_never_repeats_unknown_error_or_starts_a_worker(
    tmp_path, monkeypatch, message, expected
):
    monkeypatch.setattr(rooms, "LOCAL", tmp_path)
    launches = []

    async def launch(*args, **kwargs):
        if "--version" in args:
            return SimpleNamespace(communicate=AsyncMock(return_value=(b"local-test", b"")))
        p = args[args.index("--udp-port") + 1]
        launches.append(p)
        kwargs["stderr"].write((message.format(port=p) + "\n").encode())
        kwargs["stderr"].flush()
        return SimpleNamespace(returncode=1, wait=AsyncMock(return_value=1))

    monkeypatch.setattr(rooms.asyncio, "create_subprocess_exec", launch)
    lab = rooms.Lab()
    with pytest.raises(RuntimeError, match="Media server failed"):
        async with lab:
            pytest.fail("Accepted a failed server")
    assert len(launches) == expected


@pytest.mark.asyncio
async def test_recovers_only_before_ready_and_closes_one_replacement(tmp_path, monkeypatch):
    monkeypatch.setattr(rooms, "LOCAL", tmp_path)
    earlier = SimpleNamespace(returncode=1, wait=AsyncMock(return_value=1))
    current = SimpleNamespace(returncode=None, wait=AsyncMock(return_value=0))
    current.terminate = lambda: setattr(current, "returncode", 0)
    launched = []

    async def launch(*args, **kwargs):
        if "--version" in args:
            return SimpleNamespace(communicate=AsyncMock(return_value=(b"local-test", b"")))
        udp = int(args[args.index("--udp-port") + 1])
        web = int(args[args.index("--port") + 1])
        launched.append((web, udp))
        if len(launched) == 1:
            kwargs["stderr"].write(
                f"listen udp 127.0.0.1:{udp}: bind: address already in use\n".encode()
            )
            kwargs["stderr"].flush()
            return earlier
        return current

    @asynccontextmanager
    async def ready(self, url, **kwargs):
        assert url == f"http://127.0.0.1:{launched[-1][0]}/"
        assert kwargs["allow_redirects"] is False
        yield SimpleNamespace(status=200)

    monkeypatch.setattr(rooms.asyncio, "create_subprocess_exec", launch)
    monkeypatch.setattr(rooms.aiohttp.ClientSession, "get", ready)
    async with rooms.Lab() as lab:
        assert lab.server is current
        assert len(launched) == 2
        assert lab.url == f"ws://127.0.0.1:{launched[-1][0]}"
        assert lab.active is None
        earlier.wait.assert_awaited_once()
    current.wait.assert_awaited_once()


@pytest.mark.skipif(os.environ.get("MEDIA_TEST") != "1", reason="Opt-in native LiveKit loopback")
@pytest.mark.asyncio
async def test_real_server_recovers_if_udp_taken_after_probe(tmp_path, monkeypatch):
    binary = rooms.LOCAL / "bin" / "livekit-server"
    if binary.is_file():
        monkeypatch.setenv("LIVEKIT_SERVER", str(binary))
    monkeypatch.setattr(rooms, "LOCAL", tmp_path)
    requested = []
    with socket.socket(type=socket.SOCK_DGRAM) as owner:

        def lose_first_udp():
            numbers = ports.room_ports()
            if not requested:
                owner.bind((LOCAL, numbers[-1]))
            requested.append(numbers)
            return numbers

        monkeypatch.setattr(rooms, "room_ports", lose_first_udp)
        async with rooms.Lab() as lab:
            assert len(requested) == 2
            assert requested[0][-1] != requested[1][-1]
            assert lab.url == f"ws://127.0.0.1:{requested[1][0]}"
            assert lab.server.returncode is None
            assert lab.active is None
        assert lab.server.returncode is not None
        assert owner.getsockname()[1] == requested[0][-1]
