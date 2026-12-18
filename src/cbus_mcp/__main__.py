"""``python -m cbus_mcp [--transport http|stdio]``."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

import uvicorn
from pydantic import ValidationError

from . import privileges
from .config import Settings
from .logging_setup import configure_logging
from .server import build_http_app, create_server

log = logging.getLogger("cbus_mcp")


def _settings(argv: list[str] | None) -> Settings:
    parser = argparse.ArgumentParser(prog="cbus_mcp", description="C-Bus MCP server")
    parser.add_argument(
        "--transport", choices=["http", "stdio"], help="overrides CBUS_MCP_TRANSPORT"
    )
    args = parser.parse_args(argv)
    overrides = {"transport": args.transport} if args.transport else {}
    return Settings(**overrides)


async def _run_stdio(settings: Settings) -> None:
    mcp, service = create_server(settings)
    await service.start()
    try:
        await mcp.run_stdio_async()
    finally:
        await service.stop()


def main(argv: list[str] | None = None) -> int:
    try:
        privileges.apply()
    except privileges.PrivilegeError as exc:
        print(f"cbus_mcp: {exc}", file=sys.stderr)
        return 2
    try:
        settings = _settings(argv)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'settings'}: {e['msg']}" for e in exc.errors()
        )
        print(f"cbus_mcp: invalid configuration: {problems}", file=sys.stderr)
        return 2
    configure_logging(settings.transport, settings.log_level)
    log.info(
        "starting transport=%s read_only=%s cgate=%s:%s project=%s networks=%s",
        settings.transport,
        settings.read_only,
        settings.cgate_host,
        settings.cgate_port,
        settings.cgate_project,
        settings.cgate_networks,
    )
    if settings.transport == "stdio":
        asyncio.run(_run_stdio(settings))
    else:
        mcp, service = create_server(settings)
        app = build_http_app(settings, mcp, service)
        uvicorn.run(app, host=settings.http_host, port=settings.http_port, log_config=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
