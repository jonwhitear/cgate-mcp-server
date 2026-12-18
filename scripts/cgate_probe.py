#!/usr/bin/env python3
"""Read-only C-Gate probe (Phase 0).

Standard library only. Run with ``python -I scripts/cgate_probe.py ...``.

Safety model: every command passes through ``check_command`` which only accepts
verbs on a hard-coded read allowlist. There is no free-form command argument.
``HELP <topic>`` is the one parameterised form and the topic is validated.

Raw captures (real names, IPs, layout) go to the gitignored ``captures/``
directory. HELP output goes to ``docs/cgate-help/<topic>.txt`` (generic text).
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

# Verbs that only read state. Anything else is refused (fail closed).
READ_ALLOWLIST = frozenset(
    {"NOOP", "GET", "SHOW", "TREEXML", "TREE", "DBGET", "DBGETXML", "HELP", "ID", "OID"}
)

# Exact read-only forms of verbs that are otherwise write/session commands.
# Bare LOGIN reports the current access level (HELP LOGIN); PROJECT LIST lists
# loaded projects. Any argument makes them non-matching and so refused.
READ_EXACT_FORMS = frozenset({"LOGIN", "PROJECT LIST", "NET LIST"})

# Commands whose HELP text the plan needs saved (HELP itself is read-only).
DEFAULT_HELP_TOPICS = [
    "",  # bare HELP: full command list
    "ON",
    "OFF",
    "RAMP",
    "TERMINATE_RAMP",
    "TERMINATERAMP",
    "GET",
    "SET",
    "TREEXML",
    "DBGET",
    "DBSET",
    "DBGETXML",
    "PROJECT",
    "TRIGGER",
    "NOOP",
    "LOGIN",
    "FILE",
    "ID",
    "NET",
    "LIGHTING",
    "DO",
    "ACCESS",
    "CONFIG",
]

HELP_TOPIC_RE = re.compile(r"^[A-Za-z_?]+( [A-Za-z_]+)?$")
FINAL_RE = re.compile(r"^(?:\[[^\]\s]+\]\s+)?(\d{3})(?P<sep>[ -])")
BANNER_TIMEOUT_S = 5.0
CMD_TIMEOUT_S = 15.0
IDLE_TIMEOUT_S = 4.0


class RefusedCommand(Exception):
    pass


def check_command(cmd: str) -> str:
    """Return the command if it is a permitted read; raise otherwise."""
    if any(c in cmd for c in "\r\n\0"):
        raise RefusedCommand(f"control characters in command: {cmd!r}")
    body = cmd.strip()
    body = re.sub(r"^\[[^\]\s]+\]\s*", "", body)  # optional [id] prefix
    if not body:
        raise RefusedCommand("empty command")
    verb = body.split(None, 1)[0].upper()
    if " ".join(body.upper().split()) in READ_EXACT_FORMS:
        return cmd.strip()
    if verb not in READ_ALLOWLIST:
        raise RefusedCommand(f"verb {verb!r} is not on the read allowlist")
    return cmd.strip()


class Probe:
    def __init__(self, host: str, port: int, outdir: Path, helpdir: Path) -> None:
        self.host, self.port = host, port
        self.outdir, self.helpdir = outdir, helpdir
        self.reader: asyncio.StreamReader
        self.writer: asyncio.StreamWriter
        self.seq = 0

    async def connect(self) -> None:
        self.reader, self.writer = await asyncio.wait_for(
            # DBGETXML returns the XML as very long lines: raise the 64 KiB default.
            asyncio.open_connection(self.host, self.port, limit=64 * 1024 * 1024),
            timeout=10,
        )

    async def read_response(self, first_timeout: float) -> bytes:
        """Read lines until a final line (NNN<space>) or the stream goes idle."""
        raw = b""
        timeout = first_timeout
        deadline = time.monotonic() + CMD_TIMEOUT_S
        while time.monotonic() < deadline:
            try:
                line = await asyncio.wait_for(self.reader.readline(), timeout=timeout)
            except TimeoutError:
                break
            if not line:
                break
            raw += line
            timeout = IDLE_TIMEOUT_S
            m = FINAL_RE.match(line.decode("latin-1"))
            if m and m.group("sep") == " ":
                break
        return raw

    async def banner(self) -> bytes:
        return await self.read_response(BANNER_TIMEOUT_S)

    async def send(self, cmd: str) -> bytes:
        cmd = check_command(cmd)
        self.writer.write(cmd.encode("ascii") + b"\r\n")
        await self.writer.drain()
        return await self.read_response(CMD_TIMEOUT_S)

    def save(self, name: str, command: str | None, data: bytes) -> None:
        self.seq += 1
        path = self.outdir / f"{self.seq:02d}_{name}.txt"
        header = f"# command: {command}\n" if command is not None else "# banner\n"
        path.write_bytes(header.encode() + data)
        print(f"  saved {path} ({len(data)} bytes)")

    async def run_step(self, name: str, cmd: str) -> bytes:
        print(f"> {cmd}")
        data = await self.send(cmd)
        first = data.decode("latin-1", "replace").splitlines()[:1]
        print(f"  < {first[0] if first else '(no response)'}")
        self.save(name, cmd, data)
        return data

    async def help_topic(self, topic: str) -> None:
        if topic and not HELP_TOPIC_RE.match(topic):
            raise RefusedCommand(f"bad HELP topic: {topic!r}")
        cmd = f"HELP {topic}".strip()
        print(f"> {cmd}")
        data = await self.send(cmd)
        fname = (topic or "_index").lower().replace(" ", "_").replace("?", "q")
        self.helpdir.mkdir(parents=True, exist_ok=True)
        (self.helpdir / f"{fname}.txt").write_bytes(data)
        text = data.decode("latin-1", "replace").splitlines()
        print(f"  < {text[0] if text else '(no response)'} ({len(text)} lines)")

    async def close(self) -> None:
        self.writer.close()
        try:
            await self.writer.wait_closed()
        except OSError:
            pass


async def main_async(args: argparse.Namespace) -> int:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    outdir = Path(args.captures_dir) / stamp
    outdir.mkdir(parents=True, exist_ok=True)
    probe = Probe(args.host, args.port, outdir, Path(args.help_dir))
    await probe.connect()
    print(f"connected to {args.host}:{args.port}; captures -> {outdir}")
    probe.save("banner", None, await probe.banner())

    if args.help_for:
        await probe.help_topic(args.help_for)
        await probe.close()
        return 0

    p, n = args.project, args.network
    if args.help_all:
        for topic in DEFAULT_HELP_TOPICS:
            await probe.help_topic(topic)
        await probe.close()
        return 0

    await probe.run_step("noop", "NOOP")
    await probe.run_step("noop_tagged", "[1] NOOP")
    await probe.run_step("login_access_level", "LOGIN")
    await probe.run_step("project_list", "PROJECT LIST")
    await probe.run_step("net_list", "NET LIST")
    await probe.run_step("get_cgate_version", "GET cgate version")
    await probe.run_step("get_cgate_networks", "GET cgate networks")
    await probe.run_step("treexml", f"TREEXML {n}")
    await probe.run_step("dbgetxml_network", f"DBGETXML //{p}/{n}")
    if args.group is not None:
        await probe.run_step("get_group_level", f"GET //{p}/{n}/56/{args.group} level")
        await probe.run_step("dbget_group_tag", f"DBGET //{p}/{n}/56/{args.group}/TagName")
    if args.unit is not None:
        await probe.run_step("get_unit_all", f"GET //{p}/{n}/p/{args.unit} *")
        await probe.run_step("get_unit_params", f"GET //{p}/{n}/p/{args.unit} ?")
        await probe.run_step("get_unit_param_descriptions", f"GET //{p}/{n}/p/{args.unit} ??")
    await probe.run_step("bad_address", f"GET //{p}/{n}/56/999 level")
    await probe.close()
    return 0


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Read-only C-Gate probe (Phase 0)")
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=20023)
    ap.add_argument("--project", required=True)
    ap.add_argument("--network", required=True)
    ap.add_argument("--group", type=int, help="lighting group (app 56) to read")
    ap.add_argument("--unit", type=int, help="unit number to read")
    ap.add_argument("--captures-dir", default="captures")
    ap.add_argument("--help-dir", default="docs/cgate-help")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--help-all", action="store_true", help="save HELP for the plan's commands")
    mode.add_argument("--help-for", metavar="TOPIC", help="run HELP <TOPIC> and save it")
    return ap.parse_args()


def main() -> int:
    try:
        return asyncio.run(main_async(parse_args()))
    except RefusedCommand as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    except (TimeoutError, OSError) as exc:
        print(f"connection error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
