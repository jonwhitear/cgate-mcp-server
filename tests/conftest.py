from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from mcp.server.mcpserver import MCPServer

from cbus_mcp.cgate.client import CGateClient
from cbus_mcp.config import Settings
from cbus_mcp.server import create_server
from cbus_mcp.service import CGateService
from tests.fake_cgate import FakeCGate


@pytest.fixture
async def fake() -> AsyncIterator[FakeCGate]:
    server = FakeCGate()
    await server.start()
    yield server
    await server.stop()


@pytest.fixture
async def client(fake: FakeCGate) -> AsyncIterator[CGateClient]:
    c = CGateClient(
        "127.0.0.1",
        fake.port,
        project="HOME",
        read_only=False,
        timeout_s=2.0,
        keepalive_s=0,
        backoff_initial_s=0.0,
    )
    yield c
    await c.close()


@pytest.fixture
async def ro_client(fake: FakeCGate) -> AsyncIterator[CGateClient]:
    c = CGateClient(
        "127.0.0.1", fake.port, project="HOME", read_only=True, timeout_s=2.0, keepalive_s=0
    )
    yield c
    await c.close()


def make_settings(fake: FakeCGate, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "cgate_host": "127.0.0.1",
        "cgate_port": fake.port,
        "cgate_project": "HOME",
        "cgate_networks": "254",
        "cgate_timeout_s": 2.0,
        "transport": "http",
        "auth_token": "s3cret-token",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


@pytest.fixture
async def mcp_pair(fake: FakeCGate) -> AsyncIterator[tuple[MCPServer, CGateService]]:
    settings = make_settings(fake)
    mcp, service = create_server(settings)
    await service.start()
    yield mcp, service
    await service.stop()


@pytest.fixture
async def write_pair(fake: FakeCGate) -> AsyncIterator[tuple[MCPServer, CGateService]]:
    mcp, service = create_server(make_settings(fake, read_only=False))
    await service.start()
    yield mcp, service
    await service.stop()
