"""Run as a non-root user, even when the container is started as root.

The container image already starts as UID 10001. If a runtime overrides that with root
(``docker run --user 0``), the server drops to ``CBUS_MCP_UID`` / ``CBUS_MCP_GID`` (default
10001) before doing anything else, and never continues as UID 0. When already non-root the
variables cannot change the user, so a mismatch only produces a warning on stderr.

Nothing here may write to stdout: with the stdio transport it is the JSON-RPC channel.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from typing import Any

DEFAULT_ID = 10001


class PrivilegeError(Exception):
    """CBUS_MCP_UID / CBUS_MCP_GID is invalid, or privileges could not be dropped."""


def _parse_id(environ: Mapping[str, str], name: str) -> int | None:
    raw = environ.get(name, "")
    if raw == "":
        return None
    if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= 65534:
        raise PrivilegeError(f"{name} must be an integer 1-65534 (got {raw!r})")
    return int(raw)


def apply(environ: Mapping[str, str] | None = None, _os: Any = os) -> None:
    """Validate the id variables, then drop root privileges if running as root."""
    environ = os.environ if environ is None else environ
    uid_wanted = _parse_id(environ, "CBUS_MCP_UID")
    gid_wanted = _parse_id(environ, "CBUS_MCP_GID")
    if not hasattr(_os, "geteuid"):  # not POSIX: nothing to drop
        return
    if _os.geteuid() == 0:
        uid = uid_wanted or DEFAULT_ID
        gid = gid_wanted or uid
        try:
            _os.setgroups([])
            _os.setgid(gid)
            _os.setuid(uid)
        except OSError as exc:
            raise PrivilegeError(f"cannot drop privileges to {uid}:{gid}: {exc}") from exc
        if _os.geteuid() == 0 or _os.getuid() == 0:
            raise PrivilegeError("still running as root after dropping privileges")
        return
    if uid_wanted is not None and uid_wanted != _os.getuid():
        print(
            f"cbus_mcp: started as uid {_os.getuid()}; ignoring CBUS_MCP_UID={uid_wanted} "
            "(set the user in the runtime)",
            file=sys.stderr,
        )
    if gid_wanted is not None and gid_wanted != _os.getgid():
        print(
            f"cbus_mcp: started as gid {_os.getgid()}; ignoring CBUS_MCP_GID={gid_wanted} "
            "(set the group in the runtime)",
            file=sys.stderr,
        )
