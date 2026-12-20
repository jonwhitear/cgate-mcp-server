from __future__ import annotations

from typing import Any

import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer

from cbus_mcp.service import CGateService
from cbus_mcp.tools.read import (
    _channel_logic,
    _delay_seconds,
    _fan_speeds,
    _key_blocks,
    _pp_byte,
    _pp_byte_list,
    _pp_secondary_application,
    _scene_slots,
)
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
    # Unit 1 is a dimmer: no secondary (trigger) application, so no control-app group.
    assert data["control_app_group"] is None and data["control_app_group_name"] is None
    assert data["button_groups"] == [
        255,
        5,
        10,
        255,
        1,
        11,
        12,
        255,
        255,
        255,
        255,
        255,
        255,
        255,
        255,
        255,
    ]
    assert data["programming_parameters"]["GroupAddress"] == (
        "0xff 0x5 0xa 0xff 0x1 0xb 0xc 0xff 0xff 0xff 0xff 0xff 0xff 0xff 0xff 0xff"
    )


async def test_get_unit_decodes_control_app_group_for_a_switch(mcp_pair: Pair) -> None:
    """Unit 15 is a real keypad from the Phase 0/6 capture: secondary app 202 (trigger), with
    ControlAppGroupAddress=7 and GroupAddress matching the values seen live against C-Gate
    (docs/spike-unit-programming.md). Confirms get_unit decodes button/scene wiring correctly."""
    data = await ok(mcp_pair, "get_unit", {"network": 254, "unit": 15})
    assert data["control_app_group"] == 7
    assert data["control_app_group_name"] == "Group 7"  # sanitized fixture name for trigger grp 7
    assert data["button_groups"] == [250, 1, 5, 254, 42, 255, 255, 251, 249]


def _keys(data: Any) -> dict[int, list[tuple[int, int]]]:
    return {k["key"]: [(g["application"], g["group"]) for g in k["groups"]] for k in data["keys"]}


@pytest.mark.parametrize(
    ("unit", "expected"),
    [
        # KEYB4: key 3 drives two blocks; keys 2 and 4 only trigger scenes.
        (10, {1: [(56, 17)], 2: [], 3: [(56, 23), (56, 24)], 4: []}),
        # Keys are not in block order, and key 2's block is on the secondary application.
        (
            15,
            {
                1: [(56, 1)],
                2: [(202, 5)],
                3: [(56, 250)],
                4: [(56, 254)],
                5: [(56, 42)],
                8: [(56, 251)],
            },
        ),
        # Keys 5 and 6 reach back to earlier blocks.
        (16, {1: [(56, 12)], 5: [(56, 1)], 6: [(56, 12)]}),
        # An output unit has no BlockAllocation.
        (1, {}),
    ],
)
async def test_get_unit_maps_keys_through_block_allocation(
    mcp_pair: Pair, unit: int, expected: dict[int, list[tuple[int, int]]]
) -> None:
    data = await ok(mcp_pair, "get_unit", {"network": 254, "unit": unit})
    assert _keys(data) == expected


def test_key_blocks_skips_unused_blocks_and_tolerates_missing_parameters() -> None:
    assert _key_blocks("0x3 0x2", [7, 255], None) == [(1, [(0, 7, False)])]
    assert _key_blocks(None, [7], "0x0") == []
    assert _key_blocks("0x1", [], None) == []


@pytest.mark.parametrize(
    ("unit", "expected"),
    [
        (2, {3: (19, [18]), 5: (21, [22]), 6: (3, [40]), 7: (3, [40])}),
        (5, {1: (27, [41]), 3: (28, [252])}),
        (1, {}),
    ],
)
async def test_get_unit_decodes_channel_logic(
    mcp_pair: Pair, unit: int, expected: dict[int, tuple[int, list[int]]]
) -> None:
    data = await ok(mcp_pair, "get_unit", {"network": 254, "unit": unit})
    assert {
        c["channel"]: (c["group"], [g["group"] for g in c["logic_groups"]]) for c in data["logic"]
    } == expected
    assert all(c["function"] == "minimum" for c in data["logic"])


def test_channel_logic_skips_unused_logic_groups() -> None:
    groups = [1] * 12 + [255, 9]
    pp = {"LogicGA13Associations": "0x1", "LogicGA14Associations": "0x0 0x1"}
    assert _channel_logic(pp, groups) == [(2, [9])]
    assert _channel_logic({}, []) == []


async def test_get_unit_names_sensor_key_functions_and_triggers(mcp_pair: Pair) -> None:
    data = await ok(mcp_pair, "get_unit", {"network": 254, "unit": 11})
    keys = {k["key"]: k for k in data["keys"]}
    assert {n: (keys[n]["sensor_function"], keys[n]["triggers"]) for n in (1, 2, 3)} == {
        1: ("Day Move", ["movement_in_light"]),
        2: ("Night Move", ["movement_in_dark"]),
        3: ("Sunset", ["dark"]),
    }
    assert keys[3]["groups"] == []
    assert keys[2]["actions"] == {
        "short_press": "on",
        "short_release": "retrigger_timer",
        "long_press": "retrigger_timer",
        "long_release": "idle",
    }


async def test_get_unit_leaves_unknown_commands_raw_on_keypads(mcp_pair: Pair) -> None:
    data = await ok(mcp_pair, "get_unit", {"network": 254, "unit": 10})
    key = data["keys"][0]
    assert key["actions"]["short_release"] == "0xb"
    assert key["sensor_function"] is None and key["triggers"] == []


async def test_get_unit_decodes_fan_settings(mcp_pair: Pair) -> None:
    fan = (await ok(mcp_pair, "get_unit", {"network": 254, "unit": 20}))["fan"]
    assert fan["kickstart_seconds"] == 3.0 and fan["changeover_seconds"] == 1.0
    assert (fan["low_to_medium_level"], fan["medium_to_high_level"]) == (85, 170)
    assert fan["speed_labels"] == ["Off", "Low", "Medium", "High"]
    assert fan["speeds"] == 3
    assert (fan["trigger_group"], fan["action_selector"]) == (2, 0)
    assert fan["trigger_group_name"] == "Group 2"


async def test_get_unit_has_no_fan_settings_for_other_units(mcp_pair: Pair) -> None:
    assert (await ok(mcp_pair, "get_unit", {"network": 254, "unit": 1}))["fan"] is None


@pytest.mark.parametrize(
    ("low", "high", "speeds"), [(0, 0, 1), (127, 127, 2), (85, 170, 3), (None, 170, None)]
)
def test_fan_speeds(low: int | None, high: int | None, speeds: int | None) -> None:
    assert _fan_speeds(low, high) == speeds


@pytest.mark.parametrize(("raw", "seconds"), [("0x7d", 2.0), ("0x3e", 1.0), (None, None)])
def test_delay_seconds(raw: str | None, seconds: float | None) -> None:
    assert _delay_seconds(raw) == seconds


async def test_get_unit_no_control_app_group_assigned(mcp_pair: Pair) -> None:
    """Unit 11 has a secondary application but ControlAppGroupAddress=0xff (unassigned)."""
    data = await ok(mcp_pair, "get_unit", {"network": 254, "unit": 11})
    assert data["control_app_group"] is None and data["control_app_group_name"] is None


async def test_get_unit_unknown_to_tag_database_has_empty_programming_data(
    mcp_pair: Pair,
) -> None:
    """A unit address absent from the DBGETXML tree degrades gracefully, not an error."""
    data = await ok(mcp_pair, "get_unit", {"network": 254, "unit": 99})
    assert data["programming_parameters"] == {}
    assert data["control_app_group"] is None and data["button_groups"] == []


async def test_get_unit_decodes_a_single_scene(mcp_pair: Pair) -> None:
    """Unit 9 (MBR_LHS) has exactly one stored scene: 19 groups, all level 0 ("all off"),
    matching what the owner described from Toolkit's own UI."""
    data = await ok(mcp_pair, "get_unit", {"network": 254, "unit": 9})
    assert len(data["scenes"]) == 1
    scene = data["scenes"][0]
    assert scene["action"] == 1
    assert len(scene["groups"]) == 19
    assert all(g["level"] == 0 and g["percent"] == 0 for g in scene["groups"])
    by_group = {g["group"]: g["name"] for g in scene["groups"]}
    assert by_group[0] == "Group 0" and by_group[1] == "Group 1" and by_group[3] == "Group 3"
    assert {g["group"] for g in scene["groups"]} == {
        0,
        1,
        3,
        5,
        6,
        7,
        8,
        10,
        11,
        12,
        13,
        19,
        21,
        26,
        27,
        28,
        43,
        45,
        251,
    }


async def test_get_unit_decodes_multiple_scenes_in_slot_order(mcp_pair: Pair) -> None:
    """Unit 23 (KITCH_SW) has 3 stored scenes, matching the exact group levels observed live
    after firing trigger_action on this network's Kitchen Trigger Group with actions 1, 2, 3
    (see docs/spike-unit-programming.md 6.2)."""
    data = await ok(mcp_pair, "get_unit", {"network": 254, "unit": 23})
    scenes = {s["action"]: {g["group"]: g["level"] for g in s["groups"]} for s in data["scenes"]}
    assert set(scenes) == {1, 2, 3}
    assert scenes[1] == {18: 153, 40: 153, 22: 255}
    assert scenes[2] == {18: 255, 40: 255, 22: 255}
    assert scenes[3] == {18: 153, 40: 76, 22: 204}


async def test_get_unit_no_scene_data_despite_pointers_present(mcp_pair: Pair) -> None:
    """Unit 29 (BED2SW) lists 4 non-0xff SceneTablePointer entries but every slot is empty
    (all 0xff): the pointer count is not a reliable signal, scenes must stay empty."""
    data = await ok(mcp_pair, "get_unit", {"network": 254, "unit": 29})
    assert data["scenes"] == []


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


# -- pure decode helpers --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("0x7", 7), ("0xff", 255), (" 0x1  ", 1), (None, None), ("", None), ("garbage", None)],
)
def test_pp_byte(raw: str | None, expected: int | None) -> None:
    assert _pp_byte(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0xff 0x5 0xa", [255, 5, 10]),
        ("0x0", [0]),
        (None, []),
        ("", []),
        ("0x1 garbage 0x2", []),  # fail safe to empty, not a partially-decoded list
    ],
)
def test_pp_byte_list(raw: str | None, expected: list[int]) -> None:
    assert _pp_byte_list(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0x38 0xca", 202),
        ("0x38 0xff", None),  # 255 means unassigned
        ("0x38", None),  # no second byte
        (None, None),
    ],
)
def test_pp_secondary_application(raw: str | None, expected: int | None) -> None:
    assert _pp_secondary_application(raw) == expected


def _hex(values: list[int]) -> str:
    return " ".join(hex(v) for v in values)


def test_scene_slots_single_slot() -> None:
    pointer = _hex([0xA2, 0xFF, 0xFF, 0xFF])
    table = _hex([0x0, 0x0, 0x1, 0x0] + [0xFF] * 16)
    assert _scene_slots(pointer, table) == [(1, [(0, 0), (1, 0)])]


def test_scene_slots_multiple_slots_in_order() -> None:
    pointer = _hex([0xA2, 0xB6, 0xCA, 0xDE])
    table = _hex(
        [0x12, 0x99]
        + [0xFF] * 18  # slot 0 (action 1): one entry
        + [0xFF] * 20  # slot 1 (action 2): genuinely empty (0xff, 0xff throughout)
        + [0x12, 0x99, 0x28, 0x4C]
        + [0xFF] * 16  # slot 2 (action 3): two entries
        + [0xFF] * 20  # slot 3 (action 4): empty
    )
    assert _scene_slots(pointer, table) == [
        (1, [(0x12, 0x99)]),
        (3, [(0x12, 0x99), (0x28, 0x4C)]),
    ]


def test_scene_slots_single_pointer_slot_spans_to_end_of_table() -> None:
    """With only one valid pointer there is no 'next slot' boundary: the slot must be allowed
    to run to the end of the table, not be clipped at a fixed 20 bytes (the real bug this test
    guards against: MBR_LHS has 19 entries = 38 bytes in a single slot)."""
    pointer = _hex([0xA2, 0xFF, 0xFF, 0xFF])
    entries = [
        (g, 0) for g in (0, 1, 3, 5, 6, 7, 8, 10, 11, 12, 13, 19, 21, 26, 27, 28, 43, 45, 251)
    ]
    flat = [b for pair in entries for b in pair]
    table = _hex(flat + [0xFF] * (80 - len(flat)))
    assert _scene_slots(pointer, table) == [(1, entries)]


def test_scene_slots_all_empty_despite_valid_pointers() -> None:
    pointer = _hex([0xA2, 0xB6, 0xCA, 0xDE])
    table = _hex([0xFF] * 80)
    assert _scene_slots(pointer, table) == []


@pytest.mark.parametrize(
    ("pointer", "table"),
    [
        (None, _hex([0x0, 0x0])),
        (_hex([0xA2]), None),
        ("", _hex([0x0, 0x0])),
        (_hex([0xFF, 0xFF, 0xFF, 0xFF]), _hex([0x0, 0x0] + [0xFF] * 18)),  # no base slot
    ],
)
def test_scene_slots_missing_or_unusable_input(pointer: str | None, table: str | None) -> None:
    assert _scene_slots(pointer, table) == []
