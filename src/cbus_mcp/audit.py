"""Audit logging for every write: one JSON line at start and one at finish.

Lines go to the ``cbus_mcp.audit`` logger, which logging_setup routes to stdout in http mode
and stderr in stdio mode. The logger is pinned to INFO so audit lines survive a higher
LOG_LEVEL. The auth token never reaches this module.
"""

from __future__ import annotations

import contextlib
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from .cgate.client import COMMAND_RECORDER
from .cgate.protocol import CGateError

audit_log = logging.getLogger("cbus_mcp.audit")
audit_log.setLevel(logging.INFO)


@dataclass
class AuditEntry:
    tool: str
    args: dict[str, Any]
    request_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    commands: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    def note(self, **values: Any) -> None:
        """Attach facts to the end line, e.g. ``previous`` and ``applied`` values."""
        self.extra.update(values)


def _emit(phase: str, entry: AuditEntry, **fields: Any) -> None:
    record: dict[str, Any] = {
        "ts": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "event": "cbus_write",
        "phase": phase,
        "tool": entry.tool,
        "args": entry.args,
        "request_id": entry.request_id,
        **fields,
    }
    audit_log.info(json.dumps(record, default=str, sort_keys=False))


@contextlib.asynccontextmanager
async def audited(tool: str, args: dict[str, Any]) -> AsyncIterator[AuditEntry]:
    """Wrap a write: start line, run, end line (ok or error). Re-raises any exception."""
    entry = AuditEntry(tool=tool, args=args)
    _emit("start", entry)
    started = time.monotonic()
    token = COMMAND_RECORDER.set(entry.commands)
    outcome: dict[str, Any] = {"outcome": "ok", "cgate_code": 200, "cgate_message": "OK"}
    try:
        yield entry
    except BaseException as exc:
        if isinstance(exc, CGateError):
            outcome = {"outcome": "error", "cgate_code": exc.code, "cgate_message": exc.message}
        else:
            outcome = {
                "outcome": "error",
                "error": type(exc).__name__,
                "message": str(exc)[:300],
            }
        raise
    finally:
        COMMAND_RECORDER.reset(token)
        _emit(
            "end",
            entry,
            cgate_command=entry.commands,
            duration_ms=round((time.monotonic() - started) * 1000),
            **outcome,
            **entry.extra,
        )
