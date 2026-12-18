"""Asyncio C-Gate command-port client: one connection, one command in flight."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import itertools
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

from .protocol import (
    CGateError,
    CGateUnavailable,
    CommandKind,
    CommandRejected,
    ProtocolError,
    ReadOnlyError,
    ResponseLine,
    check_wire_safe,
    classify,
    error_for,
    parse_line,
)
from .xml import NetworkTree, TagDatabase, parse_tag_database, parse_tree_xml, xml_text

log = logging.getLogger("cbus_mcp.cgate")

# When set (by the audit module), every *write* command actually sent is appended here.
COMMAND_RECORDER: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar(
    "cgate_command_recorder", default=None
)

# DBGETXML returns the whole tag database as a few very long lines (170 KB observed).
_STREAM_LIMIT = 64 * 1024 * 1024

# //PROJECT/NET, //PROJECT/NET/APP/GROUP, //PROJECT/NET/p/UNIT, optionally ending /TagName
_ADDR = r"//[A-Za-z0-9_]{1,32}/\d{1,3}(?:/(?:\d{1,3}/\d{1,3}|p/\d{1,3})(?:/TagName)?)?"
_ADDR_RE = re.compile(rf"^{_ADDR}$")
_PARAM_RE = re.compile(r"^[A-Za-z0-9_*?]{1,40}$")
_PROJECT_RE = re.compile(r"^[A-Za-z0-9_]{1,32}$")
_TEXT_FORBIDDEN = re.compile(r'["\x00-\x1f\x7f]')


@dataclass(frozen=True, slots=True)
class NetworkState:
    network: int
    state: str
    interface_state: str

    @property
    def is_open(self) -> bool:
        return self.state == "ok" and self.interface_state == "running"


class CGateClient:
    """Talks to C-Gate's command port.

    Commands are serialised with a lock. In read-only mode any command that is not on the
    read allowlist (see ``protocol.classify``) raises ``ReadOnlyError`` before a byte is
    written to the socket. The one exception is ``open_network``, a server-issued session
    command that is never reachable from ``command()``.
    """

    def __init__(
        self,
        host: str,
        port: int = 20023,
        *,
        project: str,
        read_only: bool = True,
        timeout_s: float = 10.0,
        keepalive_s: float = 60.0,
        backoff_initial_s: float = 1.0,
        backoff_max_s: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not _PROJECT_RE.match(project):
            raise CommandRejected(f"invalid project name: {project!r}")
        self._host, self._port, self._project = host, port, project
        self._read_only = read_only
        self._timeout_s = timeout_s
        self._keepalive_s = keepalive_s
        self._backoff_initial_s, self._backoff_max_s = backoff_initial_s, backoff_max_s
        self._clock = clock
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()
        self._ids = itertools.count(1)
        self._failures = 0
        self._next_attempt = 0.0
        self._keepalive_task: asyncio.Task[None] | None = None
        self.banner: str = ""

    # -- connection management ---------------------------------------------------------

    @property
    def connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    @property
    def read_only(self) -> bool:
        return self._read_only

    async def connect(self) -> None:
        """Open the connection now (also done lazily by the first command)."""
        async with self._lock:
            await self._ensure_connected()
        if self._keepalive_s > 0 and self._keepalive_task is None:
            self._keepalive_task = asyncio.create_task(self._keepalive_loop())

    async def start(self) -> None:
        """Connect if possible and start the keepalive loop, even if C-Gate is down now.

        A failed first connection is logged, not raised: the keepalive keeps retrying (with
        backoff), so the client recovers by itself once C-Gate is reachable.
        """
        try:
            await self.connect()
        except CGateUnavailable as exc:
            log.warning("initial C-Gate connection failed: %s", exc)
        if self._keepalive_s > 0 and self._keepalive_task is None:
            self._keepalive_task = asyncio.create_task(self._keepalive_loop())

    async def close(self) -> None:
        if self._keepalive_task is not None:
            self._keepalive_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._keepalive_task
            self._keepalive_task = None
        await self._drop()

    async def _open(self) -> None:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self._host, self._port, limit=_STREAM_LIMIT),
            timeout=self._timeout_s,
        )
        try:
            raw = await asyncio.wait_for(reader.readline(), timeout=self._timeout_s)
            banner = parse_line(raw.decode("utf-8", "replace"))
            if banner.code != 201:
                raise ProtocolError(f"unexpected banner: {banner.code} {banner.text}")
        except BaseException:
            writer.close()
            raise
        self._reader, self._writer, self.banner = reader, writer, banner.text

    async def _ensure_connected(self) -> None:
        if self.connected:
            return
        now = self._clock()
        if now < self._next_attempt:
            raise CGateUnavailable(f"reconnect backoff, retry in {self._next_attempt - now:.1f}s")
        try:
            await self._open()
        except (OSError, TimeoutError, ProtocolError) as exc:
            self._failures += 1
            delay = min(self._backoff_max_s, self._backoff_initial_s * 2 ** (self._failures - 1))
            self._next_attempt = now + delay
            raise CGateUnavailable(f"cannot connect to C-Gate: {exc}") from exc
        self._failures = 0

    async def _drop(self) -> None:
        writer, self._reader, self._writer = self._writer, None, None
        if writer is not None:
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()

    async def _keepalive_loop(self) -> None:
        while True:
            await asyncio.sleep(self._keepalive_s)
            if self._lock.locked():
                continue  # a command is in flight, so the link is not idle
            try:
                await self.command("NOOP")
            except (CGateUnavailable, CGateError) as exc:
                log.warning("keepalive failed: %s", exc)

    # -- raw command -------------------------------------------------------------------

    async def command(self, cmd: str) -> list[ResponseLine]:
        """Send one command and return its response lines.

        Raises CommandRejected, ReadOnlyError (before anything is sent), CGateUnavailable,
        or a CGateError subclass for 4xx/5xx/6xx responses.
        """
        cmd = check_wire_safe(cmd)
        if self._read_only and classify(cmd) is not CommandKind.READ:
            raise ReadOnlyError(f"read-only mode: refusing to send {cmd.split()[0].upper()}")
        return await self._execute(cmd)

    async def _execute(self, cmd: str) -> list[ResponseLine]:
        async with self._lock:
            await self._ensure_connected()
            assert self._reader is not None and self._writer is not None  # noqa: S101
            tag = f"c{next(self._ids)}"
            recorder = COMMAND_RECORDER.get()
            if recorder is not None and classify(cmd) is not CommandKind.READ:
                recorder.append(cmd)
            try:
                async with asyncio.timeout(self._timeout_s):
                    self._writer.write(f"[{tag}] {cmd}\r\n".encode("ascii"))
                    await self._writer.drain()
                    lines = await self._read_response(self._reader, tag)
            except (TimeoutError, OSError) as exc:
                await self._drop()
                raise CGateUnavailable(f"{type(exc).__name__} talking to C-Gate: {exc}") from exc
        for line in lines:
            if line.code >= 400:
                raise error_for(line.code, line.text, cmd)
        return lines

    @staticmethod
    async def _read_response(reader: asyncio.StreamReader, tag: str) -> list[ResponseLine]:
        lines: list[ResponseLine] = []
        while True:
            raw = await reader.readline()
            if not raw:
                raise ConnectionResetError("connection closed by C-Gate")
            try:
                line = parse_line(raw.decode("utf-8", "replace"))
            except ProtocolError:
                log.debug("ignoring non-response line: %r", raw[:80])
                continue
            if line.tag not in (None, tag):
                continue  # belongs to another command
            lines.append(line)
            if line.final:
                return lines

    # -- validation helpers --------------------------------------------------------------

    @staticmethod
    def _addr(address: str) -> str:
        if not _ADDR_RE.match(address):
            raise CommandRejected(f"invalid C-Gate address: {address!r}")
        return address

    @staticmethod
    def _int(name: str, value: int, low: int, high: int) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise CommandRejected(f"{name} must be an integer {low}-{high}, got {value!r}")
        return value

    # -- typed helpers: reads ------------------------------------------------------------

    async def noop(self) -> None:
        await self.command("NOOP")

    async def tree_xml(self, network: int) -> NetworkTree:
        net = self._int("network", network, 0, 255)
        return parse_tree_xml(await self.command(f"TREEXML {net}"))

    async def db_get_xml(self, path: str) -> str:
        """Raw tag-database XML for an address such as ``//HOME/254``."""
        return xml_text(await self.command(f"DBGETXML {self._addr(path)}"))

    async def tag_database(self, network: int) -> TagDatabase:
        net = self._int("network", network, 0, 255)
        return parse_tag_database(await self.command(f"DBGETXML //{self._project}/{net}"))

    async def db_get(self, path: str) -> str:
        lines = await self.command(f"DBGET {self._addr(path)}")
        for line in lines:
            if line.code == 342 and "=" in line.text:
                return line.text.partition("=")[2]
        raise ProtocolError(f"no 342 value in DBGET response for {path}")

    async def get(self, address: str, param: str = "") -> dict[str, str]:
        if param and not _PARAM_RE.match(param):
            raise CommandRejected(f"invalid parameter name: {param!r}")
        lines = await self.command(f"GET {self._addr(address)} {param}".strip())
        values: dict[str, str] = {}
        for line in lines:
            if line.code != 300:
                continue
            _, _, rest = line.text.partition(": ")
            key, sep, value = rest.partition("=")
            if sep:
                values[key] = value
        return values

    async def network_state(self, network: int) -> NetworkState | None:
        """State of one network from ``NET LIST``, or None if it is not listed."""
        net = self._int("network", network, 0, 255)
        for line in await self.command("NET LIST"):
            if line.code != 131:
                continue
            fields = dict(p.split("=", 1) for p in line.text.split() if "=" in p)
            if fields.get("network") == str(net):
                return NetworkState(net, fields.get("State", ""), fields.get("InterfaceState", ""))
        return None

    # -- typed helpers: writes (blocked in read-only mode) -------------------------------

    async def on(self, address: str) -> None:
        await self.command(f"ON {self._addr(address)}")

    async def off(self, address: str) -> None:
        await self.command(f"OFF {self._addr(address)}")

    async def ramp(self, address: str, level: int, duration_s: int = 0) -> None:
        lvl = self._int("level", level, 0, 255)
        dur = self._int("duration_s", duration_s, 0, 1020)
        await self.command(f"RAMP {self._addr(address)} {lvl} {dur}s")

    async def terminate_ramp(self, address: str) -> None:
        await self.command(f"TERMINATERAMP {self._addr(address)}")

    async def trigger(self, address: str, action: int) -> None:
        act = self._int("action", action, 0, 255)
        await self.command(f"TRIGGER EVENT {self._addr(address)} {act}")

    async def db_set(self, path: str, value: str) -> None:
        if not value or len(value) > 64 or _TEXT_FORBIDDEN.search(value):
            raise CommandRejected("tag value must be 1-64 printable characters without quotes")
        await self.command(f"DBSET {self._addr(path)} {value}")

    async def project_save(self) -> None:
        await self.command("PROJECT SAVE")

    # -- session command (server-issued only) --------------------------------------------

    async def open_network(self, network: int) -> None:
        """``NET OPEN //PROJECT/NET``: allowed in read-only mode, never reachable via command().

        Call only after ``network_state`` shows the network closed and the operator has
        enabled auto-open. Needs Admin access on the C-Gate side.
        """
        net = self._int("network", network, 0, 255)
        await self._execute(f"NET OPEN //{self._project}/{net}")
