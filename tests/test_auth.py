from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

import httpx
import pytest
import uvicorn

from cbus_mcp.server import build_http_app, create_server
from tests.conftest import make_settings
from tests.fake_cgate import FakeCGate

TOKEN = "s3cret-token"
INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "t", "version": "0"},
    },
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@contextlib.asynccontextmanager
async def serve(fake: FakeCGate, **overrides: object) -> AsyncIterator[str]:
    settings = make_settings(fake, **overrides)
    mcp, service = create_server(settings)
    app = build_http_app(settings, mcp, service)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None, lifespan="on")
    )
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


@pytest.fixture
async def base(fake: FakeCGate) -> AsyncIterator[str]:
    async with serve(fake) as url:
        yield url


async def post(url: str, headers: dict[str, str]) -> httpx.Response:
    async with httpx.AsyncClient() as c:
        return await c.post(f"{url}/mcp", json=INIT, headers={**MCP_HEADERS, **headers})


async def test_no_token_is_401(base: str) -> None:
    r = await post(base, {})
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "header",
    ["Bearer wrong", f"Basic {TOKEN}", TOKEN, "Bearer", f"Bearer {TOKEN}x", f"Bearer x{TOKEN}"],
)
async def test_bad_credentials_are_401(base: str, header: str) -> None:
    assert (await post(base, {"Authorization": header})).status_code == 401


async def test_correct_token_reaches_mcp(base: str) -> None:
    r = await post(base, {"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200 and "cbus-mcp" in r.text


async def test_scheme_is_case_insensitive(base: str) -> None:
    assert (await post(base, {"Authorization": f"bearer {TOKEN}"})).status_code == 200


async def test_other_paths_need_token(base: str) -> None:
    async with httpx.AsyncClient() as c:
        assert (await c.get(f"{base}/anything")).status_code == 401


async def test_health_is_open(base: str) -> None:
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{base}/healthz")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


async def test_readyz_ok_then_503_when_cgate_stops(fake: FakeCGate, base: str) -> None:
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{base}/readyz")
        assert r.status_code == 200
        body = r.json()
        assert body["ready"] is True and body["read_only"] is True
        assert body["networks"] == {"254": "open"}
        await fake.stop()
        await asyncio.sleep(0.1)
        r = await c.get(f"{base}/readyz")
        assert r.status_code == 503 and r.json()["ready"] is False


async def test_readyz_503_when_network_closed(fake: FakeCGate, base: str) -> None:
    fake.network_open = False
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{base}/readyz")
    assert r.status_code == 503 and r.json()["networks"] == {"254": "closed"}


async def test_readyz_recovers_when_cgate_returns(fake: FakeCGate) -> None:
    async with serve(fake, cgate_networks="254") as url, httpx.AsyncClient() as c:
        assert (await c.get(f"{url}/readyz")).status_code == 200
        port = fake.port
        await fake.stop()
        await asyncio.sleep(0.1)
        assert (await c.get(f"{url}/readyz")).status_code == 503
        await fake.start(port)
        for _ in range(100):  # lazy reconnect happens on the next probe or keepalive
            if (await c.get(f"{url}/readyz")).status_code == 200:
                break
            await asyncio.sleep(0.1)
        else:
            pytest.fail("readyz never recovered")


async def test_starts_even_if_cgate_is_down(fake: FakeCGate) -> None:
    await fake.stop()
    async with serve(fake) as url, httpx.AsyncClient() as c:
        assert (await c.get(f"{url}/healthz")).status_code == 200
        assert (await c.get(f"{url}/readyz")).status_code == 503


async def test_token_never_logged(fake: FakeCGate, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    async with serve(fake) as url:
        await post(url, {"Authorization": "Bearer wrong-guess"})
        await post(url, {"Authorization": f"Bearer {TOKEN}"})
    assert TOKEN not in caplog.text and "wrong-guess" not in caplog.text


async def test_dns_rebinding_protection_when_hosts_configured(fake: FakeCGate) -> None:
    async with serve(fake, allowed_hosts="cbus.lan") as url:
        r = await post(url, {"Authorization": f"Bearer {TOKEN}", "Host": "evil.example"})
        assert r.status_code in (400, 403, 421)
        ok = await post(url, {"Authorization": f"Bearer {TOKEN}", "Host": "cbus.lan"})
        assert ok.status_code == 200


async def test_health_probes_work_with_host_allowlist_and_a_pod_ip_host(fake: FakeCGate) -> None:
    """Kubelet probes use the pod IP as Host: a configured allowlist must not break them."""
    async with serve(fake, allowed_hosts="cbus-mcp.home.svc.example:8080") as url:
        async with httpx.AsyncClient() as c:
            for path in ("/healthz", "/readyz"):
                r = await c.get(f"{url}{path}", headers={"Host": "10.244.1.7:8080"})
                assert r.status_code == 200, (path, r.status_code, r.text)
        ok = await post(
            url,
            {"Authorization": f"Bearer {TOKEN}", "Host": "cbus-mcp.home.svc.example:8080"},
        )
        assert ok.status_code == 200
        bad = await post(url, {"Authorization": f"Bearer {TOKEN}", "Host": "10.244.1.7:8080"})
        assert bad.status_code in (400, 403, 421)
