from __future__ import annotations

from typing import Any

import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer

from cbus_mcp.service import CGateService
from tests.conftest import make_settings
from tests.fake_cgate import FakeCGate

READ_TOOLS = {
    "list_networks",
    "list_units",
    "list_groups",
    "get_group_level",
    "get_unit",
    "list_triggers",
    "get_tag",
}

Pair = tuple[MCPServer, CGateService]


async def call(pair: Pair, name: str, args: dict[str, Any] | None = None) -> Any:
    async with Client(pair[0]) as c:
        return await c.call_tool(name, args or {})


async def ok(pair: Pair, name: str, args: dict[str, Any] | None = None) -> Any:
    result = await call(pair, name, args)
    assert not result.is_error, result.content
    return result.structured_content


async def err(pair: Pair, name: str, args: dict[str, Any] | None = None) -> str:
    result = await call(pair, name, args)
    assert result.is_error
    return str(result.content[0].text)  # type: ignore[union-attr]


async def test_tool_list_and_annotations(mcp_pair: Pair) -> None:
    async with Client(mcp_pair[0]) as c:
        tools = (await c.list_tools()).tools
    assert {t.name for t in tools} == READ_TOOLS
    for t in tools:
        assert t.annotations is not None
        assert t.annotations.read_only_hint is True
        assert t.annotations.destructive_hint is False
        assert t.description


async def test_schemas_carry_bounds(mcp_pair: Pair) -> None:
    async with Client(mcp_pair[0]) as c:
        tool = next(t for t in (await c.list_tools()).tools if t.name == "get_group_level")
    group = tool.input_schema["properties"]["group"]
    assert group["minimum"] == 0 and group["maximum"] == 255


async def test_instructions_state_the_mode(mcp_pair: Pair) -> None:
    async with Client(mcp_pair[0]) as c:
        assert "READ-ONLY" in (c.instructions or "")


async def test_list_networks(mcp_pair: Pair) -> None:
    data = await ok(mcp_pair, "list_networks")
    net = data["result"][0]
    assert net["network"] == 254 and net["open"] is True
    assert len(net["units"]) == 30 and 56 in net["applications"]


async def test_list_networks_reports_closed_network(mcp_pair: Pair, fake: FakeCGate) -> None:
    fake.network_open = False
    net = (await ok(mcp_pair, "list_networks"))["result"][0]
    assert net["open"] is False and net["units"] == [] and net["interface_state"] == "stopped"


async def test_list_units(mcp_pair: Pair) -> None:
    units = (await ok(mcp_pair, "list_units", {"network": 254}))["result"]
    one = next(u for u in units if u["unit"] == 1)
    assert (
        one["name"] == "DIMMER1" and one["type"] == "DIMDN8" and one["groups"] == [5, 10, 1, 11, 12]
    )


async def test_list_groups(mcp_pair: Pair) -> None:
    groups = (await ok(mcp_pair, "list_groups", {"network": 254}))["result"]
    assert {"group": 1, "name": "Group 1", "level": None, "percent": None} in groups
    assert all(g["group"] != 255 for g in groups)


async def test_list_groups_with_levels(mcp_pair: Pair, fake: FakeCGate) -> None:
    fake.levels[1] = 255
    groups = (await ok(mcp_pair, "list_groups", {"network": 254, "include_levels": True}))["result"]
    g1 = next(g for g in groups if g["group"] == 1)
    assert g1["level"] == 255 and g1["percent"] == 100


async def test_list_groups_levels_tolerate_a_group_without_a_live_object(
    mcp_pair: Pair, fake: FakeCGate
) -> None:
    fake.levels[1] = 128
    fake.bad_groups.add(3)
    groups = (await ok(mcp_pair, "list_groups", {"network": 254, "include_levels": True}))["result"]
    assert next(g for g in groups if g["group"] == 3)["level"] is None
    assert next(g for g in groups if g["group"] == 1)["level"] == 128


async def test_get_group_level(mcp_pair: Pair, fake: FakeCGate) -> None:
    fake.levels[12] = 128
    data = await ok(mcp_pair, "get_group_level", {"network": 254, "group": 12})
    assert data == {"network": 254, "group": 12, "level": 128, "percent": 50}


async def test_get_unit(mcp_pair: Pair) -> None:
    data = await ok(mcp_pair, "get_unit", {"network": 254, "unit": 1})
    assert data["parameters"]["Type"] == "DIMDN8" and data["parameters"]["Groups"] == "5,10,1,11,12"


async def test_list_triggers(mcp_pair: Pair) -> None:
    triggers = (await ok(mcp_pair, "list_triggers", {"network": 254}))["result"]
    assert any(a["name"] == "All on" for t in triggers for a in t["actions"])


async def test_get_tag_group(mcp_pair: Pair, fake: FakeCGate) -> None:
    fake.tags[12] = "Kitchen"
    data = await ok(mcp_pair, "get_tag", {"network": 254, "group": 12})
    assert data == {"path": "//HOME/254/56/12/TagName", "name": "Kitchen"}


async def test_get_tag_needs_exactly_one_target(mcp_pair: Pair) -> None:
    assert "exactly one" in await err(mcp_pair, "get_tag", {"network": 254})
    assert "exactly one" in await err(mcp_pair, "get_tag", {"network": 254, "group": 1, "unit": 1})


# -- validation: rejected before anything reaches C-Gate ----------------------------------


@pytest.mark.parametrize(
    ("tool", "args", "needle"),
    [
        ("get_group_level", {"network": 1, "group": 1}, "not configured"),
        ("get_group_level", {"network": 254, "group": 300}, "255"),
        ("get_unit", {"network": 254, "unit": -1}, "0"),
        ("list_units", {"network": 99}, "not configured"),
        ("list_groups", {"network": 254, "app": 999}, "not supported"),
        ("get_tag", {"network": 254, "group": 1, "app": 7}, "not supported"),
    ],
)
async def test_validation_errors(
    mcp_pair: Pair, fake: FakeCGate, tool: str, args: dict[str, Any], needle: str
) -> None:
    assert needle in await err(mcp_pair, tool, args)
    assert fake.received == []


# -- closed network / outage ---------------------------------------------------------------


async def test_closed_network_is_a_clear_error(mcp_pair: Pair, fake: FakeCGate) -> None:
    fake.network_open = False
    message = await err(mcp_pair, "get_group_level", {"network": 254, "group": 1})
    assert "not open" in message and "stopped" in message
    assert not any("level" in r for r in fake.received)  # no read against a closed network
    assert not any("NET OPEN" in r for r in fake.received)  # and no auto-open by default


async def test_auto_open_network_opens_then_reads(fake: FakeCGate) -> None:
    from cbus_mcp.server import create_server

    mcp, service = create_server(make_settings(fake, auto_open_network=True, read_only=True))
    await service.start()
    try:
        fake.network_open = False
        data = await ok((mcp, service), "get_group_level", {"network": 254, "group": 1})
        assert data["level"] == 0
        assert any(r.endswith("NET OPEN //HOME/254") for r in fake.received)
    finally:
        await service.stop()


async def test_auto_open_failure_is_reported(fake: FakeCGate) -> None:
    from cbus_mcp.server import create_server

    mcp, service = create_server(make_settings(fake, auto_open_network=True))
    await service.start()
    try:
        fake.network_open = False
        fake.open_fails = True
        message = await err((mcp, service), "get_group_level", {"network": 254, "group": 1})
        assert "not open" in message
    finally:
        await service.stop()


async def test_cgate_error_becomes_tool_error(mcp_pair: Pair) -> None:
    message = await err(mcp_pair, "get_tag", {"network": 254, "unit": 1})
    assert "C-Gate error 401" in message


async def test_cgate_down_is_a_tool_error(mcp_pair: Pair, fake: FakeCGate) -> None:
    await fake.stop()
    message = await err(mcp_pair, "get_group_level", {"network": 254, "group": 1})
    assert "unavailable" in message.lower()


async def test_open_state_is_cached_briefly(mcp_pair: Pair, fake: FakeCGate) -> None:
    await ok(mcp_pair, "get_group_level", {"network": 254, "group": 1})
    await ok(mcp_pair, "get_group_level", {"network": 254, "group": 2})
    assert sum(r.endswith("NET LIST") for r in fake.received) == 1
