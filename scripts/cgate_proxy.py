#!/usr/bin/env python3
"""Logging TCP proxy between a C-Bus Toolkit (or any C-Gate client) and C-Gate.

Phase 6 tool: records what Toolkit sends to C-Gate when it reads and programs a unit.
Standard library only. Run with ``uv run python -I scripts/cgate_proxy.py ...``.

It forwards every byte unchanged in both directions and logs complete lines with a
timestamp and direction. It is NOT read-only: whatever the client sends reaches C-Gate, which
is the point. Use it only with the owner present and a non-critical unit.

Upstream TLS: with --upstream-tls the proxy also speaks TLS to C-Gate (ports 20123-20126),
optionally presenting a client certificate (--upstream-cert/--upstream-key), because C-Gate only
allows some commands (the PP programming family) on its certificate-authenticated secure
ports. --upstream-pin-sha256 refuses any server whose certificate fingerprint differs, so the
client key can only ever be used against the intended C-Gate.

TLS: with --tls-cert/--tls-key the listening side speaks TLS (as C-Gate's 20123-20126 ports do)
and the upstream side stays plain (20023-20026), so a TLS-only client such as Toolkit can be
logged. Handshake failures (for example an untrusted certificate) are logged too.

Safety: it binds to loopback unless you pass --listen-host, and then it refuses every client
whose address is not listed with --allow-client. ``LOGIN <user> <password>`` lines are logged
with the credentials redacted. Logs hold real names and layout: keep them in ``captures/``.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import itertools
import logging
import re
import ssl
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
    label: str = "",
    upstream_ssl: ssl.SSLContext | None = None,
    upstream_pin: str | None = None,
) -> None:
    conn = next(_conn_ids)
    peer = client_w.get_extra_info("peername")[0]
    if allowed and peer not in allowed:
        log.event(conn, "!!", f"refused client {peer} (not in --allow-client)")
        client_w.close()
        return
    try:
        tls_args: dict[str, object] = (
            {"ssl": upstream_ssl, "server_hostname": upstream[0], "ssl_handshake_timeout": 15}
            if upstream_ssl
            else {}
        )
        up_r, up_w = await asyncio.open_connection(*upstream, limit=64 * 1024 * 1024, **tls_args)
    except (OSError, ssl.SSLError) as exc:
        log.event(conn, "!!", f"cannot reach C-Gate {upstream[0]}:{upstream[1]}: {exc}")
        client_w.close()
        return
    if upstream_ssl:
        sslobj = up_w.get_extra_info("ssl_object")
        fingerprint = hashlib.sha256(sslobj.getpeercert(binary_form=True)).hexdigest()
        log.event(conn, "--", f"upstream TLS {sslobj.version()} server cert sha256 {fingerprint}")
        if upstream_pin and fingerprint != upstream_pin:
            log.event(conn, "!!", "upstream certificate does not match the pin: refusing")
            up_w.close()
            client_w.close()
            return
    log.event(
        conn, "--", f"client {peer} connected{label}; proxying to {upstream[0]}:{upstream[1]}"
    )
    await asyncio.gather(
        pipe(client_r, up_w, log, conn, ">>"),  # client -> C-Gate
        pipe(up_r, client_w, log, conn, "<<"),  # C-Gate -> client
    )
    log.event(conn, "--", "connection closed")


def tls_context(cert: str, key: str) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)
    return ctx


def upstream_context(cert: str | None, key: str | None) -> ssl.SSLContext:
    """TLS client context for the C-Gate side. The server is checked by pin, not by CA."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = (
        ssl.CERT_NONE
    )  # C-Gate's certificate is self-signed; see --upstream-pin-sha256
    if cert:
        ctx.load_cert_chain(cert, key)
    return ctx


async def serve(
    listen_host: str,
    maps: list[tuple[int, int]],
    upstream_host: str,
    allowed: set[str],
    out: TextIO,
    ssl_context: ssl.SSLContext | None = None,
    upstream_ssl: ssl.SSLContext | None = None,
    upstream_pin: str | None = None,
) -> list[asyncio.Server]:
    """Listen on every (listen_port, upstream_port) pair. TLS applies to the listening side."""
    log = Logger(out)
    servers: list[asyncio.Server] = []
    for listen_port, upstream_port in maps:

        async def on_connect(
            r: asyncio.StreamReader,
            w: asyncio.StreamWriter,
            up: int = upstream_port,
            lp: int = listen_port,
        ) -> None:
            await handle(
                r,
                w,
                upstream=(upstream_host, up),
                allowed=allowed,
                log=log,
                label=f" on :{lp}{' (TLS)' if ssl_context else ''}",
                upstream_ssl=upstream_ssl,
                upstream_pin=upstream_pin,
            )

        tls_args: dict[str, object] = (
            {"ssl": ssl_context, "ssl_handshake_timeout": 15} if ssl_context else {}
        )
        servers.append(await asyncio.start_server(on_connect, listen_host, listen_port, **tls_args))
    return servers


class HandshakeLogHandler(logging.Handler):
    """Forward asyncio's TLS handshake failures into the proxy log."""

    def __init__(self, log: Logger) -> None:
        super().__init__(level=logging.WARNING)
        self._log = log

    def emit(self, record: logging.LogRecord) -> None:
        msg = record.getMessage()
        if "ssl" in msg.lower() or "handshake" in msg.lower() or record.exc_info:
            detail = f" ({record.exc_info[1]})" if record.exc_info and record.exc_info[1] else ""
            self._log.event(0, "!!", f"TLS/transport problem: {msg}{detail}"[:400])


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Logging proxy for C-Gate traffic (Phase 6)")
    ap.add_argument("--upstream-host", required=True)
    ap.add_argument("--upstream-port", type=int, default=20023)
    ap.add_argument("--listen-host", default="127.0.0.1")
    ap.add_argument("--listen-port", type=int, default=20023)
    ap.add_argument(
        "--map",
        action="append",
        default=[],
        metavar="LISTEN:UPSTREAM",
        help="extra or replacement port pair, e.g. 20123:20023 (repeatable; overrides "
        "--listen-port/--upstream-port)",
    )
    ap.add_argument("--upstream-tls", action="store_true", help="speak TLS to C-Gate too")
    ap.add_argument("--upstream-cert", help="PEM client certificate to present to C-Gate")
    ap.add_argument("--upstream-key", help="PEM private key for --upstream-cert")
    ap.add_argument(
        "--upstream-pin-sha256",
        metavar="HEX",
        help="refuse C-Gate unless its certificate has this SHA-256 fingerprint (colons ok)",
    )
    ap.add_argument("--tls-cert", help="PEM certificate: the listening side then speaks TLS")
    ap.add_argument("--tls-key", help="PEM private key for --tls-cert")
    ap.add_argument("--allow-client", action="append", default=[], metavar="IP")
    ap.add_argument("--out", help="log file (default captures/proxy-<UTC stamp>.log)")
    return ap.parse_args()


def port_maps(args: argparse.Namespace) -> list[tuple[int, int]]:
    if not args.map:
        return [(args.listen_port, args.upstream_port)]
    maps = []
    for item in args.map:
        listen, _, upstream = item.partition(":")
        maps.append((int(listen), int(upstream)))
    return maps


async def main_async(args: argparse.Namespace, out: TextIO, out_path: Path) -> None:
    ctx = tls_context(args.tls_cert, args.tls_key) if args.tls_cert else None
    up_ctx = upstream_context(args.upstream_cert, args.upstream_key) if args.upstream_tls else None
    pin = args.upstream_pin_sha256.replace(":", "").lower() if args.upstream_pin_sha256 else None
    maps = port_maps(args)
    logging.getLogger("asyncio").addHandler(HandshakeLogHandler(Logger(out)))
    servers = await serve(
        args.listen_host, maps, args.upstream_host, set(args.allow_client), out, ctx, up_ctx, pin
    )
    shown = ", ".join(f":{lp}->{args.upstream_host}:{up}" for lp, up in maps)
    print(
        f"listening on {args.listen_host} {shown}{' (TLS)' if ctx else ''}; logging to {out_path}",
        flush=True,
    )
    await asyncio.gather(*(srv.serve_forever() for srv in servers))


def main() -> None:
    args = parse_args()
    loopback = args.listen_host in ("127.0.0.1", "::1", "localhost")
    if not loopback and not args.allow_client:
        sys.exit("refusing to listen on a non-loopback address without --allow-client IP")
    if bool(args.tls_cert) != bool(args.tls_key):
        sys.exit("--tls-cert and --tls-key must be given together")
    if bool(args.upstream_cert) != bool(args.upstream_key):
        sys.exit("--upstream-cert and --upstream-key must be given together")
    if (args.upstream_cert or args.upstream_pin_sha256) and not args.upstream_tls:
        sys.exit("--upstream-cert/--upstream-pin-sha256 need --upstream-tls")
    if args.upstream_tls and not args.upstream_pin_sha256:
        sys.exit("--upstream-tls requires --upstream-pin-sha256: pin the real C-Gate certificate")
    out_path = Path(args.out or f"captures/proxy-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.log")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as out, contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main_async(args, out, out_path))


if __name__ == "__main__":
    main()
