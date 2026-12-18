"""MCP server assembly: tools, health routes and (http only) bearer-token auth."""

from __future__ import annotations

import contextlib
import hmac
import logging
from collections.abc import AsyncIterator
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from . import __version__
from .cgate.client import CGateClient
from .config import Settings
from .service import CGateService
from .tools.read import register_read_tools
from .tools.write import register_write_tools

log = logging.getLogger("cbus_mcp.server")

HEALTH_PATHS = frozenset({"/healthz", "/readyz"})


def build_instructions(read_only: bool) -> str:
    mode = (
        "READ-ONLY mode: only read tools exist; nothing can change the C-Bus installation."
        if read_only
        else "WRITE mode: write tools exist and change real lights and configuration."
    )
    return (
        "Tools for a Clipsal C-Bus installation via a C-Gate server. "
        f"{mode} Before changing anything, read the current value and tell the user."
    )


def create_server(
    settings: Settings, client: CGateClient | None = None
) -> tuple[MCPServer, CGateService]:
    """Build the MCP server and its service. The same factory serves http and stdio."""
    client = client or CGateClient(
        settings.cgate_host,
        settings.cgate_port,
        project=settings.cgate_project,
        read_only=settings.read_only,
        timeout_s=settings.cgate_timeout_s,
    )
    service = CGateService(settings, client)
    mcp = MCPServer(
        "cbus-mcp", instructions=build_instructions(settings.read_only), version=__version__
    )
    register_read_tools(mcp, service)
    if not settings.read_only:
        register_write_tools(mcp, service)

    @mcp.custom_route("/healthz", methods=["GET"])  # type: ignore[untyped-decorator]
    async def healthz(_: Request) -> Response:
        return JSONResponse({"status": "ok"})

    @mcp.custom_route("/readyz", methods=["GET"])  # type: ignore[untyped-decorator]
    async def readyz(_: Request) -> Response:
        ready, body = await service.readiness()
        return JSONResponse(body, status_code=200 if ready else 503)

    return mcp, service


class BearerAuthMiddleware:
    """Pure ASGI middleware: require ``Authorization: Bearer <token>`` except on health paths."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        self._app = app
        self._token = token.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in HEALTH_PATHS:
            await self._app(scope, receive, send)
            return
        header = dict(scope["headers"]).get(b"authorization", b"")
        scheme, _, presented = header.partition(b" ")
        if scheme.lower() == b"bearer" and hmac.compare_digest(presented.strip(), self._token):
            await self._app(scope, receive, send)
            return
        response = JSONResponse(
            {"error": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
        )
        await response(scope, receive, send)


def build_http_app(settings: Settings, mcp: MCPServer, service: CGateService) -> ASGIApp:
    """Streamable-HTTP app: /mcp (stateless), /healthz, /readyz, behind bearer auth."""
    assert settings.auth_token is not None  # noqa: S101 - enforced by Settings validation
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=bool(settings.allowed_hosts),
        allowed_hosts=settings.allowed_hosts,
    )
    inner = mcp.streamable_http_app(
        stateless_http=True, transport_security=security, host=settings.http_host
    )
    original: Any = inner.router.lifespan_context

    @contextlib.asynccontextmanager
    async def lifespan(app: Any) -> AsyncIterator[None]:
        await service.start()  # a failed first connection is logged, not fatal
        try:
            async with original(app):
                yield
        finally:
            await service.stop()

    inner.router.lifespan_context = lifespan
    return BearerAuthMiddleware(inner, settings.auth_token.get_secret_value())
