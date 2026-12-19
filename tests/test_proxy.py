from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import io
import shutil
import ssl
import subprocess
from pathlib import Path

import pytest

from tests.fake_cgate import FakeCGate

spec = importlib.util.spec_from_file_location(
    "cgate_proxy", Path(__file__).parent.parent / "scripts" / "cgate_proxy.py"
)
assert spec and spec.loader
proxy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proxy)


class Running:
    """Async context manager over the proxy's listening servers."""

    def __init__(self, servers: list[asyncio.Server]) -> None:
        self.servers = servers

    async def __aenter__(self) -> Running:
        return self

    async def __aexit__(self, *exc: object) -> None:
        for s in self.servers:
            s.close()
            await s.wait_closed()


async def start(
    fake: FakeCGate, allowed: set[str], ssl_context: ssl.SSLContext | None = None
) -> tuple[Running, io.StringIO, int]:
    out = io.StringIO()
    servers = await proxy.serve(
        "127.0.0.1", [(0, fake.port)], "127.0.0.1", allowed, out, ssl_context
    )
    return Running(servers), out, int(servers[0].sockets[0].getsockname()[1])


async def exchange(port: int, *lines: str) -> list[str]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    got = [(await reader.readline()).decode().rstrip("\r\n")]  # banner
    for line in lines:
        writer.write(line.encode() + b"\r\n")
        await writer.drain()
        got.append((await reader.readline()).decode().rstrip("\r\n"))
    writer.close()
    await writer.wait_closed()
    await asyncio.sleep(0.05)
    return got


async def test_forwards_unchanged_and_logs_both_directions(fake: FakeCGate) -> None:
    server, out, port = await start(fake, set())
    async with server:
        got = await exchange(port, "NOOP", "[x1] GET //HOME/254/56/0 level")
    assert got[0].startswith("201 Service ready") and got[1] == "200 OK."
    assert got[2] == "[x1] 300 //HOME/254/56/0: level=0"
    log = out.getvalue()
    assert ">> NOOP" in log and "<< 200 OK." in log
    assert ">> [x1] GET //HOME/254/56/0 level" in log and "<< 201 Service ready" in log
    assert "connection closed" in log
    assert fake.received == ["NOOP", "[x1] GET //HOME/254/56/0 level"]  # byte-for-byte


async def test_credentials_in_login_are_redacted(fake: FakeCGate) -> None:
    server, out, port = await start(fake, set())
    async with server:
        await exchange(port, "LOGIN alice hunter2", "[7] login bob s3cret")
    log = out.getvalue()
    assert "hunter2" not in log and "s3cret" not in log and "alice" not in log
    assert "LOGIN <credentials redacted>" in log
    assert "[7] LOGIN <credentials redacted>" in log
    assert "LOGIN alice hunter2" in fake.received  # but it is still forwarded intact


async def test_unlisted_clients_are_refused(fake: FakeCGate) -> None:
    server, out, port = await start(fake, {"192.0.2.9"})
    async with server:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        assert await reader.read() == b""  # closed with no banner
        writer.close()
    assert "refused client 127.0.0.1" in out.getvalue()
    assert fake.connections == 0


async def test_listed_client_is_allowed(fake: FakeCGate) -> None:
    server, out, port = await start(fake, {"127.0.0.1"})
    async with server:
        assert (await exchange(port, "NOOP"))[1] == "200 OK."


async def test_unreachable_upstream_is_logged_and_closes(fake: FakeCGate) -> None:
    await fake.stop()
    server, out, port = await start(fake, set())
    async with server:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        assert await reader.read() == b""
        writer.close()
    assert "cannot reach C-Gate" in out.getvalue()


def test_long_lines_are_truncated_in_the_log() -> None:
    text = proxy.format_line("347-" + "x" * 10000)
    assert len(text) < 4100 and "10004 chars, truncated" in text


@pytest.mark.parametrize("line", ["GET x level", "LOGINX", "NOOP"])
def test_only_login_lines_are_redacted(line: str) -> None:
    assert proxy.format_line(line) == line


# -- TLS termination ---------------------------------------------------------------------


@pytest.fixture
def cert_pair(tmp_path: Path) -> tuple[str, str]:
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("openssl not available")
    cert, key = tmp_path / "c.pem", tmp_path / "k.pem"
    subprocess.run(  # noqa: S603
        [
            openssl,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=proxy-test",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    return str(cert), str(key)


async def tls_exchange(port: int, *lines: str) -> list[str]:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    reader, writer = await asyncio.open_connection("127.0.0.1", port, ssl=ctx)
    got = [(await reader.readline()).decode().rstrip("\r\n")]
    for line in lines:
        writer.write(line.encode() + b"\r\n")
        await writer.drain()
        got.append((await reader.readline()).decode().rstrip("\r\n"))
    writer.close()
    await asyncio.sleep(0.05)
    return got


async def test_tls_front_with_plain_upstream(fake: FakeCGate, cert_pair: tuple[str, str]) -> None:
    server, out, port = await start(fake, set(), proxy.tls_context(*cert_pair))
    async with server:
        got = await tls_exchange(port, "NOOP", "LOGIN u p")
    assert got[0].startswith("201 Service ready") and got[1] == "200 OK."
    log = out.getvalue()
    assert "(TLS)" in log and ">> NOOP" in log
    assert "LOGIN <credentials redacted>" in log and " p\n" not in log
    assert fake.received == ["NOOP", "LOGIN u p"]  # upstream is plain and unchanged


async def test_plain_client_cannot_use_a_tls_port(
    fake: FakeCGate, cert_pair: tuple[str, str]
) -> None:
    server, _out, port = await start(fake, set(), proxy.tls_context(*cert_pair))
    async with server:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"NOOP\r\n")
        await writer.drain()
        with contextlib.suppress(ConnectionError):
            data = await asyncio.wait_for(reader.read(), 5)
            assert b"Service ready" not in data  # never got a C-Gate banner
        writer.close()
    assert fake.received == []  # nothing reached C-Gate


async def test_multiple_port_maps(fake: FakeCGate) -> None:
    out = io.StringIO()
    servers = await proxy.serve(
        "127.0.0.1", [(0, fake.port), (0, fake.port)], "127.0.0.1", set(), out
    )
    ports = [int(s.sockets[0].getsockname()[1]) for s in servers]
    async with Running(servers):
        assert ports[0] != ports[1]
        for port in ports:
            assert (await exchange(port, "NOOP"))[1] == "200 OK."


def test_port_map_parsing() -> None:
    import argparse

    ns = argparse.Namespace(map=["20123:20023", "20124:20024"], listen_port=1, upstream_port=2)
    assert proxy.port_maps(ns) == [(20123, 20023), (20124, 20024)]
    ns = argparse.Namespace(map=[], listen_port=5, upstream_port=6)
    assert proxy.port_maps(ns) == [(5, 6)]
