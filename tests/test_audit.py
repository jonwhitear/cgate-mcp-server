from __future__ import annotations

import json
import logging

import pytest

from cbus_mcp.audit import audited
from cbus_mcp.cgate.protocol import BadObjectError


def lines(caplog: pytest.LogCaptureFixture) -> list[dict[str, object]]:
    return [json.loads(r.getMessage()) for r in caplog.records if r.name == "cbus_mcp.audit"]


async def test_success_emits_start_and_end(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    async with audited("set_group", {"group": 1}) as entry:
        entry.note(previous=0, applied=255)
    start, end = lines(caplog)
    assert start["phase"] == "start" and end["phase"] == "end"
    assert start["event"] == end["event"] == "cbus_write"
    assert start["tool"] == "set_group" and start["args"] == {"group": 1}
    assert start["request_id"] == end["request_id"]
    assert end["outcome"] == "ok" and end["cgate_code"] == 200 and end["cgate_message"] == "OK"
    assert end["previous"] == 0 and end["applied"] == 255
    assert isinstance(end["duration_ms"], int) and str(start["ts"]).endswith("Z")


async def test_cgate_error_is_recorded_and_reraised(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    with pytest.raises(BadObjectError):
        async with audited("set_group", {}):
            raise BadObjectError(401, "Bad object or device ID.", "ON x")
    end = lines(caplog)[-1]
    assert end["outcome"] == "error" and end["cgate_code"] == 401
    assert end["cgate_message"] == "Bad object or device ID."


async def test_other_errors_are_recorded(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    with pytest.raises(RuntimeError):
        async with audited("set_tag", {}):
            raise RuntimeError("boom")
    end = lines(caplog)[-1]
    assert end["outcome"] == "error" and end["error"] == "RuntimeError" and end["message"] == "boom"


async def test_audit_survives_a_high_log_level() -> None:
    """Root at ERROR (LOG_LEVEL=ERROR) must not silence audit lines."""
    seen: list[logging.LogRecord] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            seen.append(record)

    root = logging.getLogger()
    handler, old_level = Capture(), root.level
    root.addHandler(handler)
    root.setLevel(logging.ERROR)
    try:
        async with audited("set_group", {}):
            pass
    finally:
        root.removeHandler(handler)
        root.setLevel(old_level)
    assert [r.name for r in seen] == ["cbus_mcp.audit", "cbus_mcp.audit"]
