#!/usr/bin/env python3
"""Logging TCP proxy between a C-Bus Toolkit (or any C-Gate client) and C-Gate.

Phase 6 tool: records what Toolkit sends to C-Gate when it reads and programs a unit.
Standard library only. Run with ``uv run python -I scripts/cgate_proxy.py ...``.

It forwards every byte unchanged in both directions and logs complete lines with a
timestamp and direction. It is NOT read-only: whatever the client sends reaches C-Gate, which
is the point. Use it only with the owner present and a non-critical unit.

Safety: it binds to loopback unless you pass --listen-host, and then it refuses every client
whose address is not listed with --allow-client. ``LOGIN <user> <password>`` lines are logged
with the credentials redacted. Logs hold real names and layout: keep them in ``captures/``.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import itertools
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

MAX_LOGGED_LINE = 4000  # DBGETXML lines are huge; keep the head and say how long it was
LOGIN_RE = re.compile(r"^(\[[^\]\s]+\]\s*)?LOGIN\s+\S.*$", re.IGNORECASE)
_conn_ids = itertools.count(1)


def format_line(text: str) -> str:
    if LOGIN_RE.match(text):
        prefix = LOGIN_RE.match(text).group(1) or ""  # type: ignore[union-attr]
        return f"{prefix}LOGIN <credentials redacted>"
    if len(text) > MAX_LOGGED_LINE:
        return f"{text[:MAX_LOGGED_LINE]}... [{len(text)} chars, truncated in log]"
    return text


class Logger:
    def __init__(self, out: TextIO) -> None:
        self._out = out

    def event(self, conn: int, arrow: str, text: str) -> None:
        stamp = datetime.now(UTC).strftime("%H:%M:%S.%f")[:-3]
        self._out.write(f"{stamp} #{conn} {arrow} {text}\n")
        self._out.flush()


async def pipe(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    log: Logger,
    conn: int,
    arrow: str,
) -> None:
    """Copy bytes unchanged; log each complete line as it goes past."""
    pending = b""
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
            pending += data
            *lines, pending = pending.split(b"\n")
            for raw in lines:
                text = raw.decode("utf-8", "replace").rstrip("\r")
                log.event(conn, arrow, format_line(text))
    except ConnectionError, asyncio.CancelledError:
        pass
    finally:
        if pending:
            log.event(conn, arrow, format_line(pending.decode("utf-8", "replace")))
        writer.close()


async def handle(
    client_r: asyncio.StreamReader,
    client_w: asyncio.StreamWriter,
    *,
    upstream: tuple[str, int],
    allowed: set[str],
    log: Logger,
) -> None:
    conn = next(_conn_ids)
    peer = client_w.get_extra_info("peername")[0]
    if allowed and peer not in allowed:
        log.event(conn, "!!", f"refused client {peer} (not in --allow-client)")
        client_w.close()
        return
    try:
        up_r, up_w = await asyncio.open_connection(*upstream, limit=64 * 1024 * 1024)
    except OSError as exc:
        log.event(conn, "!!", f"cannot reach C-Gate {upstream[0]}:{upstream[1]}: {exc}")
        client_w.close()
        return
    log.event(conn, "--", f"client {peer} connected; proxying to {upstream[0]}:{upstream[1]}")
    await asyncio.gather(
        pipe(client_r, up_w, log, conn, ">>"),  # client -> C-Gate
        pipe(up_r, client_w, log, conn, "<<"),  # C-Gate -> client
    )
    log.event(conn, "--", "connection closed")


async def serve(
    listen: tuple[str, int], upstream: tuple[str, int], allowed: set[str], out: TextIO
) -> asyncio.Server:
    log = Logger(out)

    async def on_connect(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        await handle(r, w, upstream=upstream, allowed=allowed, log=log)

    return await asyncio.start_server(on_connect, *listen)


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Logging proxy for C-Gate traffic (Phase 6)")
    ap.add_argument("--upstream-host", required=True)
    ap.add_argument("--upstream-port", type=int, default=20023)
    ap.add_argument("--listen-host", default="127.0.0.1")
    ap.add_argument("--listen-port", type=int, default=20023)
    ap.add_argument("--allow-client", action="append", default=[], metavar="IP")
    ap.add_argument("--out", help="log file (default captures/proxy-<UTC stamp>.log)")
    return ap.parse_args()


async def main_async(args: argparse.Namespace, out: TextIO, out_path: Path) -> None:
    server = await serve(
        (args.listen_host, args.listen_port),
        (args.upstream_host, args.upstream_port),
        set(args.allow_client),
        out,
    )
    print(
        f"listening on {args.listen_host}:{args.listen_port} -> "
        f"{args.upstream_host}:{args.upstream_port}; logging to {out_path}",
        flush=True,
    )
    async with server:
        await server.serve_forever()


def main() -> None:
    args = parse_args()
    loopback = args.listen_host in ("127.0.0.1", "::1", "localhost")
    if not loopback and not args.allow_client:
        sys.exit("refusing to listen on a non-loopback address without --allow-client IP")
    out_path = Path(args.out or f"captures/proxy-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.log")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as out, contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main_async(args, out, out_path))


if __name__ == "__main__":
    main()
