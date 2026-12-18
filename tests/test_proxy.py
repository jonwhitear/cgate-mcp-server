from __future__ import annotations

import asyncio
import importlib.util
import io
from pathlib import Path

import pytest

from tests.fake_cgate import FakeCGate

spec = importlib.util.spec_from_file_location(
    "cgate_proxy", Path(__file__).parent.parent / "scripts" / "cgate_proxy.py"
)
assert spec and spec.loader
proxy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proxy)


async def start(fake: FakeCGate, allowed: set[str]) -> tuple[asyncio.Server, io.StringIO, int]:
    out = io.StringIO()
    server = await proxy.serve(("127.0.0.1", 0), ("127.0.0.1", fake.port), allowed, out)
    return server, out, int(server.sockets[0].getsockname()[1])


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
    out = io.StringIO()
    server = await proxy.serve(("127.0.0.1", 0), ("127.0.0.1", fake.port), set(), out)
    port = int(server.sockets[0].getsockname()[1])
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
