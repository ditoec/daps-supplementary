"""Network rules shared by every DAPS listener (runbook §0 rule 4).

Research ports bind to an internal interface only: never 0.0.0.0, never ``::``, never an
address reachable from outside the cluster. Real addresses and the agreed port range live in
the git-ignored ``daps/docs/local-nodes.md`` and are passed on the command line; no address
is ever written into a file of this repository.
"""
from __future__ import annotations

import ipaddress
import os
import socket

# Proposed in runbook §0 rule 4; the real range is agreed with the Spark administrator and kept in local-nodes.md.
DEFAULT_PORT_RANGE = (47100, 47199)


class BindRefused(ValueError):
    pass


EXTRA_CIDRS_ENV = "DAPS_INTERNAL_CIDRS"


def _extra_internal() -> list:
    """Operator-declared internal ranges (opt-in, env ``DAPS_INTERNAL_CIDRS``, comma-separated CIDRs). Needed for a
    rented pod's private network when it lies in the shared address space 100.64.0.0/10, which Python does not
    classify as private. Unset: nothing changes."""
    return [ipaddress.ip_network(x.strip(), strict=False)
            for x in os.environ.get(EXTRA_CIDRS_ENV, "").split(",") if x.strip()]


def check_bind_address(addr: str) -> str:
    """Return ``addr`` if it is a loopback or private (internal) IP literal, else raise.

    Host names are refused too: they can resolve to a public address, and the address must be
    chosen by the operator, not by DNS.
    """
    if addr in ("", "0.0.0.0", "::", "*", "localhost"):
        raise BindRefused(f"refusing to bind to {addr!r}: give the internal interface's address")
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError as e:
        raise BindRefused(f"{addr!r} is not an IP literal; give the internal interface's address") from e
    if ip.is_unspecified or ip.is_multicast:
        raise BindRefused(f"refusing to bind to {addr}")
    if not (ip.is_loopback or ip.is_private or ip.is_link_local or any(ip in n for n in _extra_internal())):
        raise BindRefused(f"{addr} is not an internal address; research ports stay inside the cluster")
    return addr


def check_port(port: int, port_range: tuple[int, int] | None = None) -> int:
    """Port 0 (ephemeral) is allowed for tests on loopback only; callers check that."""
    if port_range is not None and port != 0 and not port_range[0] <= port <= port_range[1]:
        raise BindRefused(f"port {port} outside the agreed range {port_range[0]}-{port_range[1]}")
    return port


def listen(addr: str, port: int, port_range: tuple[int, int] | None = None, backlog: int = 16) -> socket.socket:
    """A listening TCP socket on an internal address only."""
    check_bind_address(addr)
    check_port(port, port_range)
    if port == 0 and not ipaddress.ip_address(addr).is_loopback:
        raise BindRefused("ephemeral ports only on loopback (tests); use the agreed range")
    fam = socket.AF_INET6 if ":" in addr else socket.AF_INET
    s = socket.socket(fam, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((addr, port))
    s.listen(backlog)
    return s


def connect(target: tuple[str, int], bind: str | None = None, timeout: float | None = 30.0) -> socket.socket:
    """A TCP connection, optionally from a given internal source address (so traffic leaves on
    the internal interface)."""
    fam = socket.AF_INET6 if ":" in target[0] else socket.AF_INET
    s = socket.socket(fam, socket.SOCK_STREAM)
    s.settimeout(timeout)
    if bind is not None:
        s.bind((check_bind_address(bind), 0))
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    s.connect(target)
    return s


def recv_exact(s: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        b = s.recv(min(1 << 20, n - len(buf)))
        if not b:
            raise ConnectionError(f"peer closed after {len(buf)} of {n} bytes")
        buf += b
    return bytes(buf)


def recv_line(s: socket.socket, limit: int = 1 << 16) -> bytes:
    buf = bytearray()
    while not buf.endswith(b"\n"):
        b = s.recv(1)
        if not b:
            raise ConnectionError("peer closed before end of line")
        buf += b
        if len(buf) > limit:
            raise ValueError("line too long")
    return bytes(buf[:-1])
