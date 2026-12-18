from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from cbus_mcp.cgate.client import CGateClient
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
