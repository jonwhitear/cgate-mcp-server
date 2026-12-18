from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from tests.fake_cgate import FakeCGate

SRC = str(Path(__file__).parent.parent / "src")


def env_for(fake: FakeCGate, **extra: str) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": SRC,
        "CBUS_MCP_CGATE_HOST": "127.0.0.1",
        "CBUS_MCP_CGATE_PORT": str(fake.port),
        "CBUS_MCP_CGATE_PROJECT": "HOME",
        "CBUS_MCP_CGATE_NETWORKS": "254",
    }
    env.update(extra)
    return env


async def run(args: list[str], env: dict[str, str], stdin: bytes = b"") -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "cbus_mcp",
        *args,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await asyncio.wait_for(proc.communicate(stdin), timeout=30)
    assert proc.returncode is not None
    return proc.returncode, out.decode(), err.decode()


async def converse(
    args: list[str], env: dict[str, str], messages: bytes, wait_ids: set[int]
) -> tuple[int, list[str], str]:
    """Send messages, keep stdin open until every id in wait_ids has been answered."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "cbus_mcp",
        *args,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    proc.stdin.write(messages)
    await proc.stdin.drain()
    lines: list[str] = []
    pending = set(wait_ids)

    async def read_until_answered() -> None:
        while pending:
            raw = await proc.stdout.readline()  # type: ignore[union-attr]
            if not raw:
                return
            line = raw.decode().strip()
            if line:
                lines.append(line)
                msg = json.loads(line)
                pending.discard(msg.get("id"))

    await asyncio.wait_for(read_until_answered(), timeout=30)
    proc.stdin.close()
    rest, err = await asyncio.wait_for(asyncio.gather(proc.stdout.read(), proc.stderr.read()), 30)
    await proc.wait()
    lines += [ln for ln in rest.decode().splitlines() if ln.strip()]
    assert proc.returncode is not None
    return proc.returncode, lines, err.decode()


async def test_http_without_token_fails_startup(fake: FakeCGate) -> None:
    code, out, err = await run([], env_for(fake))
    assert code == 2 and out == ""
    assert "AUTH_TOKEN" in err and "invalid configuration" in err


async def test_missing_required_settings_name_the_field(fake: FakeCGate) -> None:
    env = env_for(fake, CBUS_MCP_TRANSPORT="stdio")
    del env["CBUS_MCP_CGATE_HOST"]
    code, out, err = await run([], env)
    assert code == 2 and out == "" and "cgate_host" in err


INIT_PARAMS = {
    "protocolVersion": "2025-06-18",
    "capabilities": {},
    "clientInfo": {"name": "t", "version": "0"},
}


def rpc(id_: int | None, method: str, params: dict[str, Any] | None = None) -> bytes:
    msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if id_ is not None:
        msg["id"] = id_
    return json.dumps(msg).encode() + b"\n"


async def test_stdio_stdout_is_only_json_rpc(fake: FakeCGate) -> None:
    fake.levels[12] = 255
    messages = (
        rpc(1, "initialize", INIT_PARAMS)
        + rpc(None, "notifications/initialized")
        + rpc(2, "tools/list")
        + rpc(
            3, "tools/call", {"name": "get_group_level", "arguments": {"network": 254, "group": 12}}
        )
    )
    code, lines, err = await converse(["--transport", "stdio"], env_for(fake), messages, {1, 2, 3})
    assert code == 0, err
    messages_out = [json.loads(ln) for ln in lines]  # every stdout line must be JSON
    assert messages_out and all(m.get("jsonrpc") == "2.0" for m in messages_out)
    by_id = {m["id"]: m for m in messages_out if "id" in m}
    assert "get_group_level" in {t["name"] for t in by_id[2]["result"]["tools"]}
    assert by_id[3]["result"]["structuredContent"]["level"] == 255
    assert "starting transport=stdio read_only=True" in err  # logging went to stderr


async def test_stdio_needs_no_token_and_env_transport(fake: FakeCGate) -> None:
    code, out, err = await run([], env_for(fake, CBUS_MCP_TRANSPORT="stdio"), b"")
    assert code == 0 and out == "" and "transport=stdio" in err


async def test_stdio_cgate_down_still_serves_tools(fake: FakeCGate) -> None:
    await fake.stop()
    messages = (
        rpc(1, "initialize", INIT_PARAMS)
        + rpc(None, "notifications/initialized")
        + rpc(2, "tools/list")
        + rpc(
            3, "tools/call", {"name": "get_group_level", "arguments": {"network": 254, "group": 1}}
        )
    )
    code, lines, err = await converse(["--transport", "stdio"], env_for(fake), messages, {1, 2, 3})
    assert code == 0
    by_id = {json.loads(ln)["id"]: json.loads(ln) for ln in lines if '"id"' in ln}
    assert by_id[2]["result"]["tools"]
    assert by_id[3]["result"]["isError"] is True  # surfaced as a tool error, not a crash
    assert "initial C-Gate connection failed" in err
