from __future__ import annotations

import json
import logging
from typing import Any

import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer

from cbus_mcp.service import CGateService
from tests.fake_cgate import FakeCGate
from tests.test_tools_read import READ_TOOLS

Pair = tuple[MCPServer, CGateService]
WRITE_TOOLS = {"set_group", "trigger_action", "set_tag"}


async def call(pair: Pair, name: str, args: dict[str, Any]) -> Any:
    async with Client(pair[0]) as c:
        return await c.call_tool(name, args)


async def ok(pair: Pair, name: str, args: dict[str, Any]) -> Any:
    result = await call(pair, name, args)
    assert not result.is_error, result.content
    return result.structured_content


async def err(pair: Pair, name: str, args: dict[str, Any]) -> str:
    result = await call(pair, name, args)
    assert result.is_error
    return str(result.content[0].text)  # type: ignore[union-attr]


def audit_lines(caplog: pytest.LogCaptureFixture) -> list[dict[str, Any]]:
    return [json.loads(r.getMessage()) for r in caplog.records if r.name == "cbus_mcp.audit"]


def verbs(fake: FakeCGate) -> list[str]:
    """Received commands without their [tag] prefix."""
    return [r.split("] ", 1)[1] for r in fake.received]


# -- registration and annotations ------------------------------------------------------------


async def test_write_tools_registered_with_destructive_hints(write_pair: Pair) -> None:
    async with Client(write_pair[0]) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
        assert "WRITE mode" in (c.instructions or "")
    assert set(tools) == READ_TOOLS | WRITE_TOOLS
    for name in WRITE_TOOLS:
        a = tools[name].annotations
        assert a is not None and a.read_only_hint is False and a.destructive_hint is True
    for name in READ_TOOLS:
        a = tools[name].annotations
        assert a is not None and a.read_only_hint is True


async def test_write_tools_absent_in_read_only_mode(mcp_pair: Pair) -> None:
    async with Client(mcp_pair[0]) as c:
        names = {t.name for t in (await c.list_tools()).tools}
    assert not names & WRITE_TOOLS


async def test_set_tag_description_tells_agent_to_read_first(write_pair: Pair) -> None:
    async with Client(write_pair[0]) as c:
        tool = next(t for t in (await c.list_tools()).tools if t.name == "set_tag")
    text = tool.description or ""
    assert "call get_tag" in text and "keep its output" in text and "original" in text


# -- set_group -------------------------------------------------------------------------------


async def test_set_group_on_off(write_pair: Pair, fake: FakeCGate) -> None:
    data = await ok(write_pair, "set_group", {"network": 254, "group": 0, "action": "on"})
    assert data["previous_level"] == 0 and data["applied_level"] == 255
    assert data["requested_level"] == 255 and data["applied_percent"] == 100
    assert data["settled"] is True
    assert fake.levels[0] == 255
    data = await ok(write_pair, "set_group", {"network": 254, "group": 0, "action": "off"})
    assert data["previous_level"] == 255 and data["applied_level"] == 0 and fake.levels[0] == 0


async def test_set_group_ramp_and_terminate(write_pair: Pair, fake: FakeCGate) -> None:
    args = {"network": 254, "group": 0, "action": "ramp", "level": 128, "duration_s": 4}
    data = await ok(write_pair, "set_group", args)
    assert data["requested_level"] == 128 and data["applied_level"] == 128
    assert "RAMP //HOME/254/56/0 128 4s" in verbs(fake)
    data = await ok(write_pair, "set_group", {"network": 254, "group": 0, "action": "terminate"})
    assert data["requested_level"] is None and data["settled"] is None
    assert "TERMINATERAMP //HOME/254/56/0" in verbs(fake)


async def test_set_group_waits_for_laggy_cgate_to_catch_up(
    write_pair: Pair, fake: FakeCGate
) -> None:
    """Real C-Gate reports the old level for a moment after a write (seen live)."""
    fake.apply_delay_s = 0.25
    data = await ok(write_pair, "set_group", {"network": 254, "group": 0, "action": "on"})
    assert data["applied_level"] == 255 and data["settled"] is True and data["note"] == ""
    assert data["previous_level"] == 0


async def test_set_group_reports_when_the_level_never_settles(
    write_pair: Pair, fake: FakeCGate, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cbus_mcp.tools import write

    monkeypatch.setattr(write, "SETTLE_TIMEOUT_S", 0.3)
    fake.apply_delay_s = 30.0
    data = await ok(write_pair, "set_group", {"network": 254, "group": 0, "action": "on"})
    assert data["settled"] is False and data["applied_level"] == 0
    assert "old level" in data["note"]


async def test_timed_ramp_is_reported_as_in_progress(write_pair: Pair, fake: FakeCGate) -> None:
    args = {"network": 254, "group": 0, "action": "ramp", "level": 200, "duration_s": 8}
    fake.apply_delay_s = 30.0  # the fake never reaches the target within the test
    data = await ok(write_pair, "set_group", args)
    assert data["settled"] is False and "in-progress" in data["note"]


async def test_a_read_always_precedes_the_write(write_pair: Pair, fake: FakeCGate) -> None:
    await ok(write_pair, "set_group", {"network": 254, "group": 0, "action": "on"})
    sent = verbs(fake)
    assert sent.index("GET //HOME/254/56/0 level") < sent.index("ON //HOME/254/56/0")
    assert sent[-1] == "GET //HOME/254/56/0 level"  # and a read-back follows it


@pytest.mark.parametrize(
    ("args", "needle"),
    [
        ({"network": 254, "group": 0, "action": "ramp"}, "level is required"),
        ({"network": 254, "group": 0, "action": "on", "level": 5}, "only valid with action=ramp"),
        ({"network": 254, "group": 0, "action": "off", "duration_s": 5}, "only valid"),
        ({"network": 254, "group": 0, "action": "ramp", "level": 256}, "255"),
        ({"network": 254, "group": 0, "action": "ramp", "level": 5, "duration_s": 1021}, "1020"),
        ({"network": 254, "group": 0, "action": "dim"}, "action"),
        ({"network": 254, "group": 300, "action": "on"}, "255"),
        ({"network": 7, "group": 0, "action": "on"}, "not configured"),
    ],
)
async def test_set_group_validation_sends_nothing(
    write_pair: Pair,
    fake: FakeCGate,
    caplog: pytest.LogCaptureFixture,
    args: dict[str, Any],
    needle: str,
) -> None:
    caplog.set_level(logging.INFO)
    assert needle in await err(write_pair, "set_group", args)
    assert fake.received == [] and audit_lines(caplog) == []


async def test_set_group_cgate_error_is_reported_and_audited(
    write_pair: Pair, fake: FakeCGate, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    fake.bad_groups.add(9)
    message = await err(write_pair, "set_group", {"network": 254, "group": 9, "action": "on"})
    assert "C-Gate error 401" in message
    end = audit_lines(caplog)[-1]
    assert end["phase"] == "end" and end["outcome"] == "error" and end["cgate_code"] == 401


# -- trigger_action ----------------------------------------------------------------------------


async def test_trigger_action(write_pair: Pair, fake: FakeCGate) -> None:
    data = await ok(write_pair, "trigger_action", {"network": 254, "group": 1, "action": 3})
    assert data["sent"] is True
    assert fake.triggers == [("//HOME/254/202/1", 3)]


@pytest.mark.parametrize(
    "args",
    [{"network": 254, "group": 300, "action": 1}, {"network": 254, "group": 1, "action": 256}],
)
async def test_trigger_validation(write_pair: Pair, fake: FakeCGate, args: dict[str, int]) -> None:
    assert await err(write_pair, "trigger_action", args)
    assert fake.triggers == []


# -- set_tag -----------------------------------------------------------------------------------


async def test_set_tag_reads_sets_then_saves(write_pair: Pair, fake: FakeCGate) -> None:
    fake.tags[0] = "Study Light"
    data = await ok(write_pair, "set_tag", {"network": 254, "group": 0, "name": "Study Lamp"})
    assert data == {
        "path": "//HOME/254/56/0/TagName",
        "previous": "Study Light",
        "requested": "Study Lamp",
        "applied": "Study Lamp",
        "changed": True,
        "saved": True,
    }
    assert verbs(fake)[-4:] == [
        "DBGET //HOME/254/56/0/TagName",
        "DBSET //HOME/254/56/0/TagName Study Lamp",
        "DBGET //HOME/254/56/0/TagName",
        "PROJECT SAVE",
    ]
    assert fake.tags[0] == "Study Lamp" and fake.saved == 1


async def test_set_tag_revert_with_previous(write_pair: Pair, fake: FakeCGate) -> None:
    fake.tags[0] = "Study Light"
    first = await ok(write_pair, "set_tag", {"network": 254, "group": 0, "name": "Temp Name"})
    await ok(write_pair, "set_tag", {"network": 254, "group": 0, "name": first["previous"]})
    assert fake.tags[0] == "Study Light" and fake.saved == 2


async def test_set_tag_unchanged_name_writes_nothing(write_pair: Pair, fake: FakeCGate) -> None:
    fake.tags[0] = "Same"
    data = await ok(write_pair, "set_tag", {"network": 254, "group": 0, "name": "Same"})
    assert data["changed"] is False and data["saved"] is False
    assert not any(v.startswith(("DBSET", "PROJECT SAVE")) for v in verbs(fake))


async def test_set_tag_for_a_unit(write_pair: Pair, fake: FakeCGate) -> None:
    # the fake only stores group tags: a unit DBSET is refused (446) and nothing is saved
    message = await err(write_pair, "set_tag", {"network": 254, "unit": 1, "name": "New"})
    assert "401" in message or "446" in message
    assert fake.saved == 0


async def test_set_tag_dbset_failure_means_no_save(write_pair: Pair, fake: FakeCGate) -> None:
    fake.dbset_fails = True
    message = await err(write_pair, "set_tag", {"network": 254, "group": 0, "name": "X"})
    assert "446" in message and fake.saved == 0
    assert "PROJECT SAVE" not in verbs(fake)


async def test_set_tag_save_failure_is_explicit(write_pair: Pair, fake: FakeCGate) -> None:
    fake.tags[0] = "Orig"
    fake.save_fails = True
    message = await err(write_pair, "set_tag", {"network": 254, "group": 0, "name": "New"})
    assert "PROJECT SAVE failed" in message and "466" in message and "'Orig'" in message


async def test_set_tag_readback_mismatch_reverts_and_does_not_save(
    write_pair: Pair, fake: FakeCGate
) -> None:
    fake.tags[0] = "Orig"
    fake.dbset_mangles = True
    message = await err(write_pair, "set_tag", {"network": 254, "group": 0, "name": "New"})
    assert "read back" in message and "nothing was saved" in message
    assert fake.saved == 0
    assert "DBSET //HOME/254/56/0/TagName Orig" in verbs(fake)  # restore attempted


@pytest.mark.parametrize(
    "args",
    [
        {"network": 254, "group": 0, "name": 'He said "hi"'},
        {"network": 254, "group": 0, "name": "two\nlines"},
        {"network": 254, "name": "no target"},
        {"network": 254, "group": 0, "unit": 1, "name": "two targets"},
        {"network": 254, "group": 0, "name": ""},
        {"network": 254, "group": 0, "name": "x" * 65},
    ],
)
async def test_set_tag_validation(write_pair: Pair, fake: FakeCGate, args: dict[str, Any]) -> None:
    assert await err(write_pair, "set_tag", args)
    assert not any(v.startswith(("DBSET", "PROJECT SAVE")) for v in verbs(fake))


# -- audit ---------------------------------------------------------------------------------------


async def test_audit_lines_for_a_write(
    write_pair: Pair, fake: FakeCGate, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    await ok(write_pair, "set_group", {"network": 254, "group": 0, "action": "on"})
    start, end = audit_lines(caplog)
    assert start["phase"] == "start" and start["tool"] == "set_group"
    assert start["args"]["group"] == 0 and start["request_id"] == end["request_id"]
    assert end["outcome"] == "ok" and end["cgate_command"] == ["ON //HOME/254/56/0"]
    assert end["previous"] == 0 and end["requested"] == 255 and end["applied"] == 255


async def test_audit_records_set_tag_previous_and_every_write_command(
    write_pair: Pair, fake: FakeCGate, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    fake.tags[0] = "Orig"
    await ok(write_pair, "set_tag", {"network": 254, "group": 0, "name": "New"})
    end = audit_lines(caplog)[-1]
    assert end["previous"] == "Orig" and end["applied"] == "New" and end["saved"] is True
    assert end["cgate_command"] == ["DBSET //HOME/254/56/0/TagName New", "PROJECT SAVE"]


async def test_audit_never_contains_the_token(
    write_pair: Pair, fake: FakeCGate, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    await ok(write_pair, "set_group", {"network": 254, "group": 0, "action": "on"})
    assert "s3cret-token" not in caplog.text


async def test_auto_open_is_audited(fake: FakeCGate, caplog: pytest.LogCaptureFixture) -> None:
    from cbus_mcp.server import create_server
    from tests.conftest import make_settings

    caplog.set_level(logging.INFO)
    mcp, service = create_server(make_settings(fake, auto_open_network=True))
    await service.start()
    try:
        fake.network_open = False
        await ok((mcp, service), "get_group_level", {"network": 254, "group": 1})
    finally:
        await service.stop()
    end = audit_lines(caplog)[-1]
    assert end["tool"] == "auto_open_network" and end["cgate_command"] == ["NET OPEN //HOME/254"]
