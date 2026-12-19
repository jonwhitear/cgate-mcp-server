"""A fake C-Gate command port for tests.

Replays the sanitised Phase 0 fixtures and keeps mutable state (levels, tags) so write
tests can assert effects. Records every received line and byte so read-only tests can prove
nothing was sent.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_lines(name: str) -> list[str]:
    """Response lines of a fixture file (the ``# command:`` header is dropped)."""
    text = (FIXTURES / f"{name}.txt").read_bytes().decode("utf-8", "replace")
    return [ln for ln in text.splitlines() if ln and not ln.startswith("# ")]


_TAG_RE = re.compile(r"^\[([^\]\s]+)\]\s+(.*)$")
_GROUP_RE = re.compile(r"^//HOME/254/56/(\d+)$")


class FakeCGate:
    def __init__(self) -> None:
        self.received: list[str] = []
        self.bytes_received = 0
        self.levels: dict[int, int] = {}
        self.tags: dict[int, str] = {}
        self.triggers: list[tuple[str, int]] = []
        self.saved = 0
        self.network_open = True
        self.bad_groups: set[int] = set()  # groups whose level read answers 401
        self.apply_delay_s = 0.0  # lag before a lighting command shows in GET level (real C-Gate)
        self.dbset_fails = False  # DBSET answers 446
        self.dbset_mangles = False  # DBSET stores a different value than sent
        self.save_fails = False  # PROJECT SAVE answers 466
        self.open_fails = False  # make NET OPEN fail with 472
        self.delay_s = 0.0  # delay before answering each command
        self.drop_next = False  # close the connection instead of answering the next command
        self.connections = 0
        self.in_flight = 0
        self.max_in_flight = 0
        self.banner = fixture_lines("banner")[0]
        self._server: asyncio.Server | None = None
        self._port = 0
        self._writers: list[asyncio.StreamWriter] = []

    @property
    def port(self) -> int:
        """The listening port; remembered after stop() so tests can restart on it."""
        return self._port

    async def start(self, port: int = 0, ssl: object = None) -> None:
        self._server = await asyncio.start_server(
            self._handle, "127.0.0.1", port or self._port, ssl=ssl
        )
        self._port = int(self._server.sockets[0].getsockname()[1])

    async def stop(self) -> None:
        await self.disconnect_all()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def disconnect_all(self) -> None:
        for w in self._writers:
            w.close()
        self._writers.clear()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        self._writers.append(writer)
        writer.write(self.banner.encode() + b"\r\n")
        await writer.drain()
        try:
            while raw := await reader.readline():
                self.bytes_received += len(raw)
                line = raw.decode().rstrip("\r\n")
                self.received.append(line)
                self.in_flight += 1
                self.max_in_flight = max(self.max_in_flight, self.in_flight)
                try:
                    if self.delay_s:
                        await asyncio.sleep(self.delay_s)
                    if self.drop_next:
                        self.drop_next = False
                        writer.close()
                        return
                    tag = None
                    if m := _TAG_RE.match(line):
                        tag, line = m.group(1), m.group(2)
                    for out in self.respond(line):
                        writer.write((f"[{tag}] {out}" if tag else out).encode() + b"\r\n")
                    await writer.drain()
                finally:
                    self.in_flight -= 1
        except ConnectionError, asyncio.CancelledError:
            pass
        finally:
            writer.close()

    def respond(self, command: str) -> list[str]:
        words = command.split()
        verb = words[0].upper() if words else ""
        upper = " ".join(command.upper().split())
        if upper == "NOOP":
            return ["200 OK."]
        if upper == "LOGIN":
            return fixture_lines("login_access_level")
        if upper == "PROJECT LIST":
            return fixture_lines("project_list")
        if upper == "NET LIST":
            if self.network_open:
                return fixture_lines("net_list")
            return ["131 network=254 State=ok InterfaceState=stopped"]
        if upper.startswith("NET OPEN"):
            if self.open_fails:
                return ["472 Can not open network 254"]
            self.network_open = True
            return ["200 OK."]
        if upper == "PROJECT SAVE":
            if self.save_fails:
                return ["466 Can not save the project."]
            self.saved += 1
            return ["200 OK."]
        if verb == "TREEXML":
            return fixture_lines("treexml")
        if verb == "DBGETXML":
            return fixture_lines("dbgetxml_network")
        if verb == "GET":
            return self._get(words)
        if verb == "DBGET":
            return self._dbget(words)
        if verb in ("ON", "OFF", "RAMP", "TERMINATERAMP"):
            return self._lighting(verb, words)
        if verb == "DBSET":
            return self._dbset(command)
        if upper.startswith("TRIGGER EVENT") and len(words) == 4:
            self.triggers.append((words[2], int(words[3])))
            return ["200 OK."]
        return ["400 Syntax Error."]

    def _group(self, address: str) -> int | None:
        m = _GROUP_RE.match(address)
        if m is None or int(m.group(1)) > 255:
            return None
        return int(m.group(1))

    def _get(self, words: list[str]) -> list[str]:
        if len(words) == 3 and words[1] == "cgate" and words[2] == "version":
            return fixture_lines("get_cgate_version")
        if len(words) == 3 and words[2] == "level":
            group = self._group(words[1])
            if group is None:
                return [f"401 Bad object or device ID: {words[1]} (Invalid group address)"]
            if group in self.bad_groups:
                return ["401 Bad object or device ID."]
            return [f"300 {words[1]}: level={self.levels.get(group, 0)}"]
        if len(words) == 3 and words[1] == "cgate" and words[2] == "networks":
            return fixture_lines("get_cgate_networks")
        if len(words) == 3 and words[1].startswith("//HOME/254/p/") and words[2] in ("*", "?"):
            return fixture_lines("get_unit_all" if words[2] == "*" else "get_unit_params")
        return ["402 Operation not supported by: " + " ".join(words[1:2])]

    def _dbget(self, words: list[str]) -> list[str]:
        m = re.match(r"^//HOME/254/56/(\d+)/TagName$", words[1]) if len(words) == 2 else None
        if m is None:
            return [f"401 Bad object or device ID: {' '.join(words[1:])}"]
        group = int(m.group(1))
        return [f"342 254/56/{group}/TagName={self.tags.get(group, f'Group {group}')}"]

    def _dbset(self, command: str) -> list[str]:
        m = re.match(r"^DBSET //HOME/254/56/(\d+)/TagName (.+)$", command, re.I)
        if m is None or self.dbset_fails:
            return ["446 Unable to set: " + command]
        self.tags[int(m.group(1))] = m.group(2) + ("!" if self.dbset_mangles else "")
        return ["200 OK."]

    def _lighting(self, verb: str, words: list[str]) -> list[str]:
        group = self._group(words[1]) if len(words) > 1 else None
        if group is None:
            return [f"401 Bad object or device ID: {' '.join(words[1:])}"]
        if verb == "ON":
            self._apply(group, 255)
        elif verb == "OFF":
            self._apply(group, 0)
        elif verb == "RAMP":
            self._apply(group, int(words[2]))
        return ["200 OK."]

    def _apply(self, group: int, level: int) -> None:
        if self.apply_delay_s:
            asyncio.get_running_loop().call_later(
                self.apply_delay_s, self.levels.__setitem__, group, level
            )
        else:
            self.levels[group] = level
