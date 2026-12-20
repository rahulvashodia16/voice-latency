"""Loopback endpoints for the subprocesses that must bind their own sockets."""

import errno
import re
import socket
from pathlib import Path

_LOCAL = "127.0.0.1"


def room_ports() -> tuple[int, int, int]:
    """Probe the signaling and media transports together.

    Keep both TCP listeners distinct while the OS selects a UDP port. The
    server accepts numbers, not inherited sockets. A separate bounded retry
    covers another process binding between close and the child's own bind.
    """
    with socket.socket() as http, socket.socket() as tcp, socket.socket(type=socket.SOCK_DGRAM) as udp:
        for endpoint in (http, tcp, udp):
            endpoint.bind((_LOCAL, 0))
        return http.getsockname()[1], tcp.getsockname()[1], udp.getsockname()[1]


def signaling_port() -> int:
    """SIP uses a single local port number with both transports."""
    for attempt in range(8):
        with socket.socket() as tcp, socket.socket(type=socket.SOCK_DGRAM) as udp:
            tcp.bind((_LOCAL, 0))
            requested = tcp.getsockname()
            try:
                udp.bind(requested)
            except OSError as error:
                if error.errno != errno.EADDRINUSE or attempt == 7:
                    raise
                continue
            return requested[1]
    raise AssertionError("Unreachable")


_BUSY = re.compile(
    rb"\blisten (tcp|udp)4? (?:127\.0\.0\.1|0\.0\.0\.0|\[::\])?:(\d{1,5}): bind: address already in use\b"
)


def bind_conflict(path: Path, offset: int, requested: tuple[int, int, int]) -> bool:
    """Only classify diagnostics for this startup, transport and port.

    Keep the log private. An unavailable, rotated or ambiguous diagnostic
    cannot justify launching another child.
    """
    try:
        with path.open("rb") as log:
            log.seek(offset)
            written = log.read(65536)
    except OSError:
        return False
    http, tcp, udp = requested
    return any(
        int(number) in ((http, tcp) if transport == b"tcp" else (udp,))
        for transport, number in _BUSY.findall(written)
    )
